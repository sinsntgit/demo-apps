"""Business measures (app/measures.py): stewards and admins define, approve and retire a data model's KPI definitions.
Every lookup checks the company through the data model; every change is audited and kept as a version."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import measures
from ..db import get_db, now
from ..deps import audit, get_connection, get_settings, steward_up
from ..models import BusinessMeasure, BusinessMeasureVersion, User

router = APIRouter(prefix="/api/measures", tags=["measures"])


class MeasureIn(BaseModel):
    key: str
    name: str
    description: str = ""
    formula: str
    sql_expression: str = ""
    columns: list[str] = []
    source_fields: list[str] = []
    grain: str = ""
    aggregation: str = "additive"
    unit: str = "number"
    date_basis: str = ""
    exclusions: str = ""
    assumptions: list[dict] = []
    owner: str = ""
    note: str = ""


class ExpressionIn(BaseModel):
    expression: str
    run: bool = False


class SuggestIn(BaseModel):
    industry: str = ""
    model_id: int | None = None
    limit: int = 10


class NoteIn(BaseModel):
    note: str = ""


def _dto(m: BusinessMeasure, names: dict) -> dict:
    a = m.approved or {}
    return {**measures.snapshot(m), "id": m.id, "connection_id": m.connection_id, "status": m.status,
            "pending_changes": bool(m.approved) and m.status == "draft",
            "approved_version": a.get("version"), "approved_at": a.get("approved_at"), "approved_by": names.get(a.get("approved_by"), ""),
            "updated_by": names.get(m.updated_by, ""), "updated_at": m.updated_at.isoformat()}


def _names(db, user):
    return {u.id: u.name or u.email for u in db.scalars(select(User).where(User.company_id == user.company_id))}


def _measure(db: Session, user: User, measure_id: int) -> BusinessMeasure:
    m = db.get(BusinessMeasure, measure_id)
    if not m or m.company_id != user.company_id:
        raise HTTPException(404, "Not found")
    get_connection(db, user, m.connection_id)
    return m


@router.get("/{conn_id}")
def list_measures(conn_id: int, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    conn = get_connection(db, user, conn_id)
    names = _names(db, user)
    rows = db.scalars(select(BusinessMeasure).where(BusinessMeasure.connection_id == conn.id).order_by(BusinessMeasure.status == "retired", BusinessMeasure.key))
    return {"measures": [_dto(m, names) for m in rows], "aggregations": measures.AGGREGATIONS, "units": list(measures.UNITS),
            "language": "Cypher" if measures.is_graph(conn) else "SQL",
            "four_eyes": bool(get_settings(db, user.company_id)["measure_four_eyes"]),
            **_industries(db, user, conn)}


def _industries(db, user, conn) -> dict:
    """For ✨ Suggest measures: the company's report industries (names) and the data model's own, if it has one."""
    from .. import industries
    lib = industries.for_company(db, user.company_id)
    names = sorted((v["name"] for k, v in lib.items() if k != industries.DEFAULT), key=str.lower) + [lib[industries.DEFAULT]["name"]]
    own = lib.get(conn.industry or "")
    return {"industries": names, "industry": own["name"] if own else ""}


def _save(db, user, m: BusinessMeasure, body: MeasureIn):
    try:
        data = measures.clean(body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e))
    clash = db.scalar(select(BusinessMeasure.id).where(BusinessMeasure.connection_id == m.connection_id, BusinessMeasure.key == data["key"],
                                                       BusinessMeasure.id != (m.id or 0)))
    if clash:
        raise HTTPException(400, f"This data model already has a measure with the key “{data['key']}”.")
    for k, v in data.items():
        setattr(m, k, v)
    m.status, m.updated_by, m.updated_at = "draft", user.id, now()


@router.post("/{conn_id}")
def create(conn_id: int, body: MeasureIn, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    conn = get_connection(db, user, conn_id)
    if conn.db_type == "combined":
        raise HTTPException(400, "Define measures on the data models a combined data model is made of.")
    m = BusinessMeasure(company_id=conn.company_id, connection_id=conn.id, version=1)
    _save(db, user, m, body)
    db.add(m)
    db.flush()
    measures.record(db, m, "saved", user.id, body.note or "created")
    audit(db, request, user, "measure.saved", conn.name, f"{m.key} v{m.version} (new, waiting for approval)")
    db.commit()
    return _dto(m, _names(db, user))


@router.put("/item/{measure_id}")
def update(measure_id: int, body: MeasureIn, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    m = _measure(db, user, measure_id)
    if m.status == "retired":
        raise HTTPException(400, "This measure is retired. Restore it first.")
    before = measures.snapshot(m)
    _save(db, user, m, body)
    if {k: v for k, v in measures.snapshot(m).items() if k != "version"} != {k: v for k, v in before.items() if k != "version"}:
        m.version += 1
    measures.record(db, m, "saved", user.id, body.note)
    audit(db, request, user, "measure.saved", "", f"{m.key} v{m.version} (waiting for approval"
          + (f"; v{m.approved['version']} stays in force)" if m.approved else ")"))
    db.commit()
    return _dto(m, _names(db, user))


@router.post("/item/{measure_id}/approve")
def approve(measure_id: int, body: NoteIn, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    m = _measure(db, user, measure_id)
    if m.status != "draft":
        raise HTTPException(400, "There is nothing waiting for approval.")
    if get_settings(db, user.company_id)["measure_four_eyes"] and m.updated_by == user.id:
        raise HTTPException(403, "Another steward or administrator must approve this: you made the last change.")
    measures.approve(db, m, user.id, body.note)
    audit(db, request, user, "measure.approved", "", f"{m.key} v{m.version}" + (" (approved by the person who changed it)" if m.updated_by == user.id else ""))
    db.commit()
    return _dto(m, _names(db, user))


@router.post("/item/{measure_id}/retire")
def retire(measure_id: int, body: NoteIn, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    m = _measure(db, user, measure_id)
    m.status, m.updated_by, m.updated_at = "retired", user.id, now()
    measures.record(db, m, "retired", user.id, body.note)
    audit(db, request, user, "measure.retired", "", m.key)
    db.commit()
    return _dto(m, _names(db, user))


@router.post("/item/{measure_id}/restore")
def restore(measure_id: int, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    m = _measure(db, user, measure_id)
    if m.status != "retired":
        raise HTTPException(400, "This measure is not retired.")
    m.status = "approved" if m.approved and measures.snapshot(m)["version"] == m.approved.get("version") else "draft"
    measures.record(db, m, "restored", user.id)
    audit(db, request, user, "measure.restored", "", m.key)
    db.commit()
    return _dto(m, _names(db, user))


@router.get("/item/{measure_id}/versions")
def versions(measure_id: int, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    m = _measure(db, user, measure_id)
    names = _names(db, user)
    return [{"version": v.version, "action": v.action, "note": v.note, "by": names.get(v.by, ""), "at": v.at.isoformat(), "snapshot": v.snapshot}
            for v in db.scalars(select(BusinessMeasureVersion).where(BusinessMeasureVersion.measure_id == m.id).order_by(BusinessMeasureVersion.id.desc()))]


def _plain(conn):
    if conn.db_type == "combined":
        raise HTTPException(400, "Measures belong to the data models a combined data model is made of.")
    return conn


@router.get("/{conn_id}/builder")
def expression_builder(conn_id: int, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    """The fields of the data model and the functions of its database, for the expression builder."""
    return measures.builder(_plain(get_connection(db, user, conn_id)))


@router.post("/{conn_id}/check-expression")
def check_expression(conn_id: int, body: ExpressionIn, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    """Check an expression; with `run`, also compute it over all the rows this person may see (guarded, filtered, masked like any
    query). The figure is shown to the steward only - nothing is sent to the AI."""
    from .. import connectors, engine, sqlguard
    conn = _plain(get_connection(db, user, conn_id))
    out = measures.check_expression(conn, body.expression)
    if body.run and out["ok"]:
        sql = measures.trial_sql(db, conn, out)
        if not sql:
            out["trial"] = {"error": ("It uses labels without one relationship type between them (or something other than node labels and "
                                     "relationship types), so it cannot be tried here. Ask a question that uses it on the Ask page instead."
                                     if measures.is_graph(conn) else
                                     "It uses fields of tables without one confirmed join between them, so it cannot be tried here. "
                                     "Ask a question that uses it on the Ask page instead.")}
        else:
            try:
                res = engine.run_sql(db, conn, sql, get_settings(db, user.company_id), user)
                out["trial"] = {"value": res["rows"][0][0] if res["rows"] else None, "sql": sql}
            except (sqlguard.SQLBlocked, connectors.ConnectorError) as e:
                out["trial"] = {"error": str(e), "sql": sql}
    return out


@router.post("/{conn_id}/suggest")
def suggest(conn_id: int, body: SuggestIn, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    """The AI proposes measures for an industry from the data model's names, field dictionary and business notes - never data.
    Nothing is saved: the steward picks proposals, which are saved as drafts that wait for approval."""
    from .. import llm
    from .chat import _pick_model
    conn = _plain(get_connection(db, user, conn_id))
    if not (conn.schema_json or {}).get("tables"):
        raise HTTPException(400, "This data model has no schema yet. Sync the schema first (Schema tab).")
    model = _pick_model(db, user, body.model_id)
    try:
        out = measures.suggest(db, conn, model, body.industry, max(1, min(body.limit, 20)))
    except llm.LLMError as e:
        raise HTTPException(502, f"The AI model could not be reached: {e}")
    audit(db, request, user, "measure.suggested", conn.name, f"{len(out['measures'])} measures suggested for {out['industry']} by {model.name}")
    db.commit()
    return out
