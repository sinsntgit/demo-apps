"""BI reporting layer API (step 1): describe answered questions (the result contract), and validate + compute a report
specification against them. Only the person's own successful answers can be used; every answer is re-run with their own
access (row filters, masking, data-model access) - as a report is - so a report never shows more than they may see."""
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import bi, bi_ai, connectors, engine, llm, security, sqlguard
from ..db import get_db, now
from ..deps import audit, can_use, current_user, get_settings, sees_sql
from ..models import Connection, QueryRun, User

router = APIRouter(prefix="/api/bi", tags=["bi"])
MAX_RESULTS = 12
RID = re.compile(r"^r(\d{1,12})$")


class GenerateIn(BaseModel):
    result_ids: list[str]
    title: str = ""
    audience: str = ""
    template: str = ""
    period_start: str = ""
    period_end: str = ""
    model_id: int | None = None


class PreviewIn(BaseModel):
    spec: dict
    result_ids: list[str] = []


def _load(db: Session, user: User, rid: str):
    """(run, connection) if this is one of the person's own successful answers on a data model they may still use."""
    m = RID.match(str(rid))
    run = db.get(QueryRun, int(m.group(1))) if m else None
    if not run or run.user_id != user.id or run.company_id != user.company_id:
        raise LookupError("This answer was not found among your questions.")
    if run.status != "success":
        raise LookupError("This question did not run successfully; ask it again first.")
    conn = db.get(Connection, run.connection_id)
    if not conn or conn.company_id != user.company_id or not can_use(db, user, conn):
        raise LookupError("You no longer have access to the data model of this answer.")
    if not conn.is_active:
        raise LookupError("The data model of this answer is disabled.")
    return run, conn


def gather(db: Session, user: User, ids: list[str]) -> tuple[dict, dict, list[dict]]:
    """Re-run each selected answer for this person. Returns ({rid: contract}, {rid: {columns, rows, meta}}, problems)."""
    if not ids:
        raise HTTPException(400, "Select at least one answered question.")
    if len(ids) > MAX_RESULTS:
        raise HTTPException(400, f"A report can use at most {MAX_RESULTS} answers.")
    cfg = get_settings(db, user.company_id)
    contracts, data, problems = {}, {}, []
    for rid in dict.fromkeys(ids):
        try:
            run, conn = _load(db, user, rid)
            res = engine.run_sql(db, conn, run.final_sql, cfg, user, plan=run.plan)
        except LookupError as e:
            problems.append({"result_id": rid, "status": "unavailable", "message": str(e)})
            continue
        except (sqlguard.SQLBlocked, connectors.ConnectorError) as e:
            problems.append({"result_id": rid, "status": "failed", "message": f"It could not be run again: {e}"})
            continue
        c = bi.contract(db, run, conn, res["columns"], res["rows"], res["truncated"], sees_sql(user), len(res["filters"]))
        contracts[rid] = c
        data[rid] = {"columns": res["columns"], "rows": res["rows"], "meta": c["columns"]}
    return contracts, data, problems


@router.get("/results")
def results(ids: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The result contract of each selected answer (re-run now with the person's access)."""
    contracts, _, problems = gather(db, user, [x.strip() for x in ids.split(",") if x.strip()])
    return {"results": list(contracts.values()), "problems": problems, "refreshed_at": now().isoformat(timespec="seconds") + "Z"}


@router.post("/preview")
def preview(body: PreviewIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Validate a report specification against the selected answers and compute what it shows."""
    ids = body.result_ids or [str(x) for x in (body.spec.get("source_result_ids") or [])]
    contracts, data, problems = gather(db, user, ids)
    spec, errors, warnings = bi.validate(body.spec, contracts)
    for p in problems:
        warnings.append(f"{p['result_id']}: {p['message']} Its components were left out.")
    return {"spec": spec, "errors": errors, "warnings": warnings, "values": bi.resolve(spec, data) if spec else {},
            "results": {rid: {"contract": contracts[rid], "columns": data[rid]["columns"], "rows": data[rid]["rows"]} for rid in contracts},
            "refreshed_at": now().isoformat(timespec="seconds") + "Z", "valid": bool(spec) and not errors}


@router.get("/schema")
def schema(_: User = Depends(current_user)):
    """What a report specification may contain (for the editor and, in step 2, the report planner)."""
    return {"schema_version": bi.SPEC_VERSION, "components": {k: sorted(v[0]) for k, v in bi.COMPONENTS.items()},
            "column_spans": list(bi.SPANS), "number_styles": list(bi.NUMBER_STYLES), "date_styles": list(bi.DATE_STYLES),
            "aggregations": list(bi.AGGREGATIONS), "statement_kinds": list(bi.KINDS), "themes": list(bi.THEMES),
            "max_series": bi.MAX_SERIES, "max_donut_slices": bi.MAX_DONUT, "max_table_rows": bi.MAX_TABLE_ROWS}


@router.get("/options")
def options(user: User = Depends(current_user), db: Session = Depends(get_db)):
    """What the AI based Business Intelligence Assistant offers, and what its AI may see in this company."""
    return {"audiences": list(bi_ai.AUDIENCES), "templates": [{"key": k, "label": v.split(":")[0]} for k, v in bi_ai.TEMPLATES.items()],
            "ai_sees_totals": bool(get_settings(db, user.company_id)["bi_ai_sees_totals"])}


@router.post("/generate")
def generate(body: GenerateIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """AI based Business Intelligence Assistant: plan and write a report from the selected answers, then validate it and
    compute every figure on the server. Nothing is saved yet (step 3)."""
    from .chat import _pick_model
    cfg = get_settings(db, user.company_id)
    if not security.limiter.allow(f"bi:{user.id}", max(2, cfg["rate_limit_per_min"] // 4)):
        raise HTTPException(429, "Too many reports are being generated. Wait a moment and try again.")
    if body.template not in bi_ai.TEMPLATES:
        raise HTTPException(400, "Unknown report template.")
    model = _pick_model(db, user, body.model_id)
    contracts, data, problems = gather(db, user, body.result_ids)
    if not contracts:
        raise HTTPException(400, "None of the selected answers can be used: " + "; ".join(p["message"] for p in problems))
    totals = bool(cfg["bi_ai_sees_totals"])
    period = {k: v for k, v in (("start", body.period_start), ("end", body.period_end)) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", v or "")}
    opts = {"title": body.title.strip()[:200], "audience": body.audience.strip()[:80], "template": body.template, "period": period or None}
    try:
        out = bi_ai.generate(model, contracts, data, opts, totals)
    except llm.LLMError as e:
        audit(db, request, user, "bi.report_failed", ", ".join(contracts), f"model {model.name}: {str(e)[:200]}")
        db.commit()
        raise HTTPException(502, f"The AI model could not write the report: {e}")
    spec = out["spec"]
    if period and spec:
        spec["reporting_period"] = period
    errors, warnings = list(out["errors"]), list(out["warnings"])
    if spec:          # the server's own key figures and flags, then the whole report is checked once more
        spec = bi_ai.computed_narrative(spec, contracts, data, bi.resolve(spec, data))
        spec, errors2, warnings2 = bi.validate(spec, contracts)
        errors += [e for e in errors2 if e not in errors]
        warnings += [w for w in warnings2 if w not in warnings]
        if period:
            spec["reporting_period"] = period
    for p in problems:
        warnings.append(f"{p['result_id']}: {p['message']} It was left out.")
    log = out["log"]
    audit(db, request, user, "bi.report_generated", ", ".join(contracts),
          f"model {log['model']} · {log['mode']} · prompt {log['prompt_version']} · {log['calls']} calls · {log['input_tokens']}+{log['output_tokens']} tokens"
          f" · {log['ms']} ms · {len(errors)} errors · {out['removed']} statements removed")
    db.commit()
    return {"spec": spec, "errors": errors, "warnings": warnings, "values": bi.resolve(spec, data) if spec else {},
            "results": {rid: {"contract": contracts[rid], "columns": data[rid]["columns"], "rows": data[rid]["rows"]} for rid in contracts},
            "refreshed_at": now().isoformat(timespec="seconds") + "Z", "valid": bool(spec) and not errors,
            "generation": {**log, "plan": out["plan"], "ai_saw": out["views"] if sees_sql(user) else None}}
