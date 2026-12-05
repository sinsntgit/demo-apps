import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from .. import connectors, engine, neo4j_conn, security, sqlguard
from ..db import get_db, now
from .. import config
from ..deps import admin_only, audit, can_use, current_user, get_connection, get_settings, same_company, steward_up
from ..models import CombinedMember, Connection, ConnectionAccess, GraphEdge, Setting, TrainingItem, User

router = APIRouter(prefix="/api/connections", tags=["connections"])


class ConnIn(BaseModel):
    name: str
    description: str = ""
    db_type: str
    config: dict = {}
    is_active: bool = True
    restricted: bool = False
    allow_samples: bool = False
    sample_columns: list[str] = []
    masked_columns: list[str] = []
    currency: str = ""              # ISO code of the amounts in this data model, e.g. INR (reports never add up currencies)
    industry: str = ""              # report industry key (app/industries.py); "" = general


class AccessIn(BaseModel):
    user_ids: list[int]


def _public(c: Connection, db: Session, full: bool) -> dict:
    if c.db_type == "combined":
        return _public_combined(c, db, full)
    tables = (c.schema_json or {}).get("tables", [])
    out = {"id": c.id, "name": c.name, "description": c.description, "db_type": c.db_type,
           "db_label": connectors.DB_TYPES[c.db_type]["label"], "is_active": c.is_active,
           "table_count": len(tables), "currency": c.currency or "", "industry": c.industry or "",
           "schema_synced_at": c.schema_synced_at.isoformat() if c.schema_synced_at else None}
    if full:
        cfg = security.decrypt_json(c.config_enc)
        out["config"] = {k: ("" if k in connectors.SECRET_FIELDS else v) for k, v in cfg.items()}
        out["has_password"] = bool(cfg.get("password"))
        out.update(restricted=c.restricted, allow_samples=c.allow_samples, sample_columns=c.sample_columns or [],
                   masked_columns=c.masked_columns or [],
                   training_count=db.scalar(select(func.count(TrainingItem.id)).where(
                       TrainingItem.connection_id == c.id, TrainingItem.status == "approved")))
    return out


def _public_combined(c: Connection, db: Session, full: bool) -> dict:
    from .. import matching
    ms = matching.members(db, c)
    ids = [conn.id for _, conn in ms]
    status = dict(db.execute(select(GraphEdge.status, func.count()).where(
        GraphEdge.kind == "match", GraphEdge.left_connection_id.in_(ids), GraphEdge.right_connection_id.in_(ids))
        .group_by(GraphEdge.status)).all()) if ids else {}
    cfg = security.decrypt_json(c.config_enc) if c.config_enc else {}
    return {"id": c.id, "name": c.name, "description": c.description, "db_type": "combined", "db_label": connectors.DB_TYPES["combined"]["label"],
            "is_active": c.is_active, "table_count": sum(len((conn.schema_json or {}).get("tables", [])) for _, conn in ms),
            "schema_synced_at": None, "restricted": c.restricted, "members": [{"id": conn.id, "name": conn.name, "alias": m.alias} for m, conn in ms],
            "matches": {"confirmed": status.get("confirmed", 0), "suggested": status.get("suggested", 0)},
            "ready": matching.connected(db, c), "notice": cfg.get("notice", ""), "overlap_check": bool(cfg.get("overlap_check")),
            "training_count": 0, "masked_columns": [], "allow_samples": False}


def _validate(body: ConnIn, user: User, old_folder: str = ""):
    body.currency = (body.currency or "").strip().upper()
    if body.currency and not re.fullmatch(r"[A-Z]{3}", body.currency):
        raise HTTPException(400, "The currency must be a three-letter code such as INR, EUR or USD.")
    body.industry = (body.industry or "").strip()
    if body.industry and not re.fullmatch(r"[a-z][a-z0-9_]{1,39}", body.industry):
        raise HTTPException(400, "Unknown report industry.")
    if body.db_type not in connectors.DB_TYPES:
        raise HTTPException(400, "Unknown database type.")
    if body.db_type == "combined":
        raise HTTPException(400, "Create combined data models with “＋ Combined data model” on the Data models page.")
    if not body.name.strip():
        raise HTTPException(400, "Name is required.")
    folder = str((body.config or {}).get("folder") or "").strip()
    if body.db_type == "files" and folder and folder != old_folder:
        # a folder on the server could be another company's files: only the platform administrator may set one
        if not user.is_platform_admin:
            raise HTTPException(400, "Only the platform administrator can point a data model at a folder on the server. Leave the folder blank and upload the files instead.")
        try:
            inside = Path(folder).expanduser().resolve().is_relative_to(config.DATA_DIR.resolve())
        except OSError:
            inside = False
        if inside:
            raise HTTPException(400, "That folder is inside the application's own data folder. Choose a different folder.")


def _mine(db: Session, user: User, conn_id: int) -> Connection:
    c = db.get(Connection, conn_id)
    if not same_company(user, c):
        raise HTTPException(404, "Not found")
    return c


@router.get("/types")
def types(_: User = Depends(current_user)):
    return connectors.DB_TYPES


@router.get("")
def list_connections(user: User = Depends(current_user), db: Session = Depends(get_db)):
    full = user.role in ("admin", "steward")
    return [_public(c, db, full) for c in db.scalars(select(Connection).where(Connection.company_id == user.company_id)
                                                     .order_by(Connection.name)) if can_use(db, user, c)]


@router.post("")
def create(body: ConnIn, request: Request, user: User = Depends(admin_only), db: Session = Depends(get_db)):
    _validate(body, user)
    if db.scalar(select(Connection.id).where(Connection.name == body.name.strip(), Connection.company_id == user.company_id)):
        raise HTTPException(400, "A data model with this name already exists.")
    c = Connection(company_id=user.company_id, name=body.name.strip(), description=body.description, db_type=body.db_type,
                   config_enc=security.encrypt_json(body.config), is_active=body.is_active,
                   restricted=body.restricted, allow_samples=body.allow_samples,
                   sample_columns=body.sample_columns, masked_columns=body.masked_columns, created_by=user.id,
                   currency=body.currency, industry=body.industry or None)
    db.add(c)
    db.flush()
    connectors.clear_managed_folder(c.id)          # files left behind by a deleted data model that had this id
    audit(db, request, user, "connection.created", c.name, body.db_type)
    db.commit()
    return _public(c, db, True)


@router.put("/{conn_id}")
def update(conn_id: int, body: ConnIn, request: Request, user: User = Depends(admin_only),
           db: Session = Depends(get_db)):
    c = _mine(db, user, conn_id)
    if c.db_type == "combined":
        raise HTTPException(400, "Edit a combined data model from its own Edit button.")
    old = security.decrypt_json(c.config_enc)
    _validate(body, user, str(old.get("folder") or "").strip())
    if db.scalar(select(Connection.id).where(Connection.name == body.name.strip(), Connection.company_id == user.company_id,
                                             Connection.id != c.id)):
        raise HTTPException(400, "A data model with this name already exists.")
    cfg = dict(body.config)
    for k in connectors.SECRET_FIELDS:        # blank secret = keep the stored one
        if not cfg.get(k) and old.get(k):
            cfg[k] = old[k]
    if body.allow_samples and not c.allow_samples:
        audit(db, request, user, "connection.samples_enabled", c.name, ", ".join(body.sample_columns))
    c.name, c.description, c.db_type = body.name.strip(), body.description, body.db_type
    c.config_enc = security.encrypt_json(cfg)
    c.is_active, c.restricted, c.allow_samples = body.is_active, body.restricted, body.allow_samples
    c.sample_columns, c.masked_columns, c.updated_at = body.sample_columns, body.masked_columns, now()
    c.currency = body.currency
    c.industry = body.industry or None
    if not body.allow_samples and c.schema_json:    # purge previously collected sample values
        for t in c.schema_json.get("tables", []):
            for col in t["columns"]:
                col.pop("samples", None)
        c.schema_json = dict(c.schema_json)
    connectors.forget(c.id)
    audit(db, request, user, "connection.updated", c.name)
    db.commit()
    return _public(c, db, True)


@router.delete("/{conn_id}")
def remove(conn_id: int, request: Request, user: User = Depends(admin_only), db: Session = Depends(get_db)):
    c = _mine(db, user, conn_id)
    connectors.forget(c.id)
    for m in db.scalars(select(CombinedMember).where(CombinedMember.member_id == c.id)):     # combined models that used it
        comb = db.get(Connection, m.combined_id)
        if comb:
            cfg = security.decrypt_json(comb.config_enc) if comb.config_enc else {}
            cfg["notice"] = f"“{c.name}” was deleted, so it was taken out of this combined data model and the model was switched off. " \
                            "Add another data model (Edit) or delete this combined model."
            comb.config_enc, comb.is_active = security.encrypt_json(cfg), False
            audit(db, request, user, "combined.member_removed", comb.name, c.name)
    audit(db, request, user, "connection.deleted", c.name)
    for st in db.scalars(select(Setting).where(or_(Setting.key.like(f"graph_demo:%:{c.id}"), Setting.key.like(f"graph_demo_docs:%:{c.id}")))):
        db.delete(st)                               # ids are reused: a new data model must not inherit "demo already made"
    db.delete(c)
    db.commit()
    if c.db_type == "files":
        connectors.clear_managed_folder(conn_id)    # the uploaded files go with the data model
    return {"ok": True}


@router.post("/{conn_id}/test")
def test(conn_id: int, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    c = get_connection(db, user, conn_id)
    cfg = security.decrypt_json(c.config_enc) if c.config_enc else {}
    try:
        msg = connectors.test(c, cfg)
    except connectors.ConnectorError as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True, "message": msg, "write_access": connectors.write_access(c, cfg)}


@router.post("/{conn_id}/sync")
def sync_schema(conn_id: int, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    c = get_connection(db, user, conn_id)
    if c.db_type == "combined":
        raise HTTPException(400, connectors.NOT_A_SOURCE)
    try:
        schema = connectors.introspect(c, security.decrypt_json(c.config_enc))
    except connectors.ConnectorError as e:
        raise HTTPException(400, f"Could not read the schema: {e}")
    c.schema_json, c.schema_synced_at = schema, now()
    audit(db, request, user, "connection.schema_synced", c.name, f"{len(schema['tables'])} tables")
    db.commit()
    note = ""
    if c.db_type == "neo4j":                         # a bundled demo graph (sample_data/neo4j): its verified questions and demo chat
        from .. import graphdemo
        note = graphdemo.start(db, c, user)
    return {"tables": len(schema["tables"]), "columns": sum(len(t["columns"]) for t in schema["tables"]), **({"note": note} if note else {})}


_SAMPLE_QUESTIONS: dict | None = None


def _bundled_questions() -> dict:
    """{sample data model name: its sample questions}, from the bundled training files (read once)."""
    global _SAMPLE_QUESTIONS
    if _SAMPLE_QUESTIONS is None:
        import json
        _SAMPLE_QUESTIONS = {}
        for p in (config.BASE_DIR / "sample_data").glob("*_training.json"):
            try:
                spec = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                continue
            qs = spec.get("sample_questions") or spec.get("pilot_questions") or []
            if qs:
                _SAMPLE_QUESTIONS[spec["name"]] = qs
    return _SAMPLE_QUESTIONS


def _graph_sample_questions(conn: Connection) -> list[str]:
    """A Neo4j data model that holds the bundled company graph (sample_data/neo4j) is offered that graph's questions."""
    if conn.db_type != "neo4j":
        return []
    from .. import graphdemo
    spec = graphdemo.matching(conn)
    return [q["question"] for q in spec["questions"]] if spec else []


@router.get("/{conn_id}/sample-questions")
def sample_questions(conn_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Questions to try on the Ask page: a bundled sample's own list, else the data model's latest approved examples.
    Question text only - never SQL."""
    conn = get_connection(db, user, conn_id)                     # access and company checked
    qs = _bundled_questions().get(conn.name) or _graph_sample_questions(conn)
    if not qs:
        qs = list(db.scalars(select(TrainingItem.question).where(TrainingItem.connection_id == conn.id, TrainingItem.kind == "sql_pair",
                                                                  TrainingItem.status == "approved", TrainingItem.question != "")
                             .order_by(TrainingItem.id.desc()).limit(8)))
    return {"questions": qs[:10]}


@router.get("/{conn_id}/schema")
def schema(conn_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = get_connection(db, user, conn_id)
    tables = (c.schema_json or {}).get("tables", [])
    return {"synced_at": c.schema_synced_at.isoformat() if c.schema_synced_at else None,
            "tables": [{**t, "fqn": connectors.table_fqn(t), "ddl": connectors.table_ddl(t)} for t in tables]}


@router.get("/{conn_id}/access")
def get_access(conn_id: int, user: User = Depends(admin_only), db: Session = Depends(get_db)):
    _mine(db, user, conn_id)
    return {"user_ids": list(db.scalars(select(ConnectionAccess.user_id).where(
        ConnectionAccess.connection_id == conn_id)))}


@router.put("/{conn_id}/access")
def set_access(conn_id: int, body: AccessIn, request: Request, user: User = Depends(admin_only),
               db: Session = Depends(get_db)):
    c = _mine(db, user, conn_id)
    db.execute(delete(ConnectionAccess).where(ConnectionAccess.connection_id == conn_id))
    ids = {u.id for u in db.scalars(select(User).where(User.id.in_(set(body.user_ids)), User.company_id == user.company_id))}
    for uid in ids:                       # only people of this company
        db.add(ConnectionAccess(connection_id=conn_id, user_id=uid))
    audit(db, request, user, "connection.access_changed", c.name, f"{len(ids)} users")
    db.commit()
    return {"ok": True}


# ---- files for Excel / CSV data models ------------------------------------------------
def _files_conn(db, user, conn_id) -> tuple[Connection, dict]:
    c = get_connection(db, user, conn_id)
    if c.db_type != "files":
        raise HTTPException(400, "This data model is not a file folder.")
    return c, security.decrypt_json(c.config_enc)


@router.get("/{conn_id}/files")
def files(conn_id: int, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    c, cfg = _files_conn(db, user, conn_id)
    return {"folder": str(connectors.files_folder(c.id, cfg)), "files": connectors.list_files(c.id, cfg)}


@router.post("/{conn_id}/files")
async def upload_files(conn_id: int, request: Request, uploads: list[UploadFile] = File(...),
                       user: User = Depends(steward_up), db: Session = Depends(get_db)):
    c, cfg = _files_conn(db, user, conn_id)
    folder = connectors.files_folder(c.id, cfg)
    folder.mkdir(parents=True, exist_ok=True)
    saved = []
    for up in uploads:
        name = re.sub(r"[^\w.\- ]", "_", Path(up.filename or "file").name)
        if Path(name).suffix.lower() not in connectors.FILE_EXT:
            raise HTTPException(400, f"{name}: only CSV, TSV, Excel and Parquet files are supported.")
        data = await up.read()
        if len(data) > 200 * 1024 * 1024:
            raise HTTPException(400, f"{name}: file is larger than 200 MB.")
        (folder / name).write_bytes(data)
        saved.append(name)
    audit(db, request, user, "connection.files_uploaded", c.name, ", ".join(saved))
    db.commit()
    return {"saved": saved}


@router.delete("/{conn_id}/files/{name}")
def delete_file(conn_id: int, name: str, request: Request, user: User = Depends(steward_up),
                db: Session = Depends(get_db)):
    c, cfg = _files_conn(db, user, conn_id)
    path = connectors.files_folder(c.id, cfg) / Path(name).name
    if not path.is_file():
        raise HTTPException(404, "File not found")
    path.unlink()
    audit(db, request, user, "connection.file_deleted", c.name, name)
    db.commit()
    return {"ok": True}


# ---- Neo4j (graph) data models: typed Cypher, and the knowledge-graph view's expand / details / relationships ----------
class CypherIn(BaseModel):
    cypher: str


class IdsIn(BaseModel):
    ids: list[str] = []
    rel_types: list[str] = []
    limit: int = 50


def _graph_conn(db: Session, user: User, conn_id: int) -> tuple[Connection, dict]:
    c = get_connection(db, user, conn_id)          # company isolation + access rights, same as asking a question
    if c.db_type != "neo4j":
        raise HTTPException(400, "This data model is not a graph database.")
    return c, security.decrypt_json(c.config_enc)


def _graph_mask(c: Connection, graph: dict) -> dict:
    engine._mask_graph(c, {"graph": graph, "rows": []})
    return graph


@router.post("/{conn_id}/cypher")
def run_cypher(conn_id: int, body: CypherIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A person's own Cypher, run exactly like an AI-written question: guard, data filters (none allowed), mask, audit."""
    c, _ = _graph_conn(db, user, conn_id)
    cfg = get_settings(db, user.company_id)
    try:
        res = engine.run_sql(db, c, body.cypher, cfg, user)
    except sqlguard.SQLBlocked as e:
        audit(db, request, user, "query.blocked", c.name, f"cypher: {e}")
        db.commit()
        raise HTTPException(400, str(e))
    except connectors.ConnectorError as e:
        raise HTTPException(400, str(e))
    audit(db, request, user, "graph.cypher", c.name, body.cypher[:300])
    db.commit()
    return res


def _graph_call(fn, c, cfg, user, body: IdsIn, request, db, what: str):
    if engine.rowfilter.applicable(db, user, c):
        raise HTTPException(400, "Row-level data filters cannot be applied to a graph data model yet, so the graph view is not available to you.")
    try:
        out = fn()
    except neo4j_conn.Neo4jError as e:
        raise HTTPException(400, str(e))
    audit(db, request, user, f"graph.{what}", c.name, f"{len(body.ids)} node(s)")
    db.commit()
    return _graph_mask(c, out) if what != "details" else _details_mask(c, out)


def _details_mask(c: Connection, out: dict) -> dict:
    engine._mask_graph(c, {"graph": {"nodes": out["nodes"], "rels": []}, "rows": []})
    return out


@router.post("/{conn_id}/graph/expand")
def graph_expand(conn_id: int, body: IdsIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c, cfg = _graph_conn(db, user, conn_id)
    return _graph_call(lambda: neo4j_conn.neighbours(cfg, body.ids, body.limit, body.rel_types), c, cfg, user, body, request, db, "expand")


@router.post("/{conn_id}/graph/details")
def graph_details(conn_id: int, body: IdsIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c, cfg = _graph_conn(db, user, conn_id)
    return _graph_call(lambda: neo4j_conn.details(cfg, body.ids), c, cfg, user, body, request, db, "details")


@router.post("/{conn_id}/graph/between")
def graph_between(conn_id: int, body: IdsIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c, cfg = _graph_conn(db, user, conn_id)
    return _graph_call(lambda: neo4j_conn.between(cfg, body.ids), c, cfg, user, body, request, db, "between")
