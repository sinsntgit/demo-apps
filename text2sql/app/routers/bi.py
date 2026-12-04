"""BI reporting layer API (step 1): describe answered questions (the result contract), and validate + compute a report
specification against them. Only the person's own successful answers can be used; every answer is re-run with their own
access (row filters, masking, data-model access) - as a report is - so a report never shows more than they may see."""
import logging
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import bi, bi_ai, connectors, engine, graphtext, llm, security, sqlguard
from ..db import get_db, now
from ..deps import audit, can_use, current_user, get_settings, sees_sql
from ..models import Connection, QueryRun, User

log = logging.getLogger(__name__)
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
    layout: str = ""                 # "executive": the grouped review (app/bi_layout.py); "" / "standard": one part per answer
    industry: str = ""               # report industry key (app/industries.py); "" = the data model's, else general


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
        c = bi.contract(db, run, conn, res["columns"], res["rows"], res["truncated"], sees_sql(user), len(res["filters"]), res.get("graph"))
        if not run.plan:                          # dashboards show answers not from verified SQL as "not yet verified"
            from .. import dashbuild
            c["verified"] = dashbuild.verified_sql(db, conn, run.final_sql)
        contracts[rid] = c
        data[rid] = {"columns": res["columns"], "rows": res["rows"], "meta": c["columns"], "graph": res.get("graph")}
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
    """What the AI Powered BI Assistant offers, and what its AI may see in this company."""
    from .. import industries
    lib = industries.for_company(db, user.company_id)
    return {"audiences": list(bi_ai.AUDIENCES), "templates": [{"key": k, "label": v.split(":")[0]} for k, v in bi_ai.TEMPLATES.items()],
            "industries": [{"key": k, "name": v["name"]} for k, v in sorted(lib.items(), key=lambda kv: (kv[0] != "general", kv[1]["name"].lower()))],
            "ai_sees_totals": bool(get_settings(db, user.company_id)["bi_ai_sees_totals"])}


def _industry_of(db: Session, user: User, contracts: dict) -> str:
    """The report industry of the answers' data models when they agree on one (combined models: their own setting)."""
    keys = set()
    for k in contracts.values():
        conn = db.get(Connection, k["data_source"]["source_id"])
        if conn and conn.company_id == user.company_id:
            keys.add(conn.industry or "")
    return keys.pop() if len(keys) == 1 else ""


@router.post("/generate")
def generate(body: GenerateIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """AI Powered BI Assistant: plan and write a report from the selected answers, then validate it and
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
    title = body.title.strip()[:200] or (bi_ai.TEMPLATES[body.template].split(":")[0] if body.template else "")
    opts = {"title": title, "audience": body.audience.strip()[:80], "template": body.template, "period": period or None}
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
    if spec and (body.layout == "executive" or body.template == "cfo_review"):     # grouped by topic, detail in an appendix
        from .. import bi_layout, industries
        ind = industries.get(db, user.company_id, body.industry or _industry_of(db, user, contracts))
        spec, errors3, warnings3 = bi.validate(bi_layout.executive(spec, contracts, opts["audience"], ind), contracts)
        errors += [e for e in errors3 if e not in errors]
        warnings += [w for w in warnings3 if w not in warnings]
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


# ---- saved reports (step 3): stored queries, re-run for whoever opens them; every save is a version --------------------------
from types import SimpleNamespace

from ..models import Report, ReportRefresh, ReportVersion


class SaveIn(BaseModel):
    spec: dict
    result_ids: list[str] = []
    note: str = ""
    selection: dict | None = None      # dashboards: what the editor picked in the filters (preview only)


class SectionIn(BaseModel):
    section_id: str
    spec: dict
    model_id: int | None = None


def _sources_from_runs(db: Session, user: User, ids: list[str]) -> dict:
    """The stored queries of a new report, copied on the server from the person's own successful answers - never from the browser."""
    out = {}
    for rid in dict.fromkeys(ids):
        try:
            run, conn = _load(db, user, rid)
        except LookupError as e:
            raise HTTPException(400, f"{rid}: {e}")
        out[rid] = {"run_id": run.id, "connection_id": conn.id, "question": run.question, "sql": run.final_sql,
                    "plan": {"steps": [{k: st[k] for k in ("id", "source", "sql")} for st in run.plan["steps"]], "combine": run.plan["combine"]}
                    if run.plan else None}
    return out


def gather_sources(db: Session, user: User, sources: dict, filters: list | None = None, selection: dict | None = None
                   ) -> tuple[dict, dict, list[dict]]:
    """Re-run a saved report's queries for this viewer (their access, filters and masking). Dashboards: with the filters the
    viewer picked (app/dashfilter.py) - each answer's contract says which filters narrowed it and which could not."""
    from .. import dashfilter
    cfg = get_settings(db, user.company_id)
    contracts, data, problems = {}, {}, []
    for rid, src in sources.items():
        conn = db.get(Connection, src["connection_id"])
        if not conn or conn.company_id != user.company_id or not conn.is_active or not can_use(db, user, conn):
            problems.append({"result_id": rid, "status": "no_access", "message": f"“{src['question']}” uses a data model you do not have access to."})
            continue
        extra = []
        if filters and selection and conn.db_type not in ("combined", "neo4j"):       # dashboard filters are SQL; a graph answer ignores them
            extra, _ = dashfilter.for_source(db, conn, filters, selection, user)
        try:
            res = engine.run_sql(db, conn, src["sql"], cfg, user, plan=src.get("plan"), extra_filters=extra)
            if filters and selection and conn.db_type == "neo4j":
                for f in filters:               # Cypher is not rewritten: the answer is narrowed in memory (see dashfilter.neo4j_apply)
                    ls = [ln for ln in f.get("links", []) if ln["source_id"] == conn.id]
                    if selection.get(f["filter_id"]) and ls and dashfilter.neo4j_apply(res, ls, f, selection[f["filter_id"]]):
                        res.setdefault("picked_filters", []).append(dashfilter._BASE_ID - filters.index(f))
        except (sqlguard.SQLBlocked, connectors.ConnectorError) as e:
            problems.append({"result_id": rid, "status": "failed", "message": f"“{src['question']}” could not be run: {e}"})
            continue
        run = SimpleNamespace(id=src["run_id"], question=src["question"], status="success", created_at=now(), final_sql=src["sql"],
                              plan=src.get("plan"))
        c = bi.contract(db, run, conn, res["columns"], res["rows"], res["truncated"], sees_sql(user), len(res["filters"]), res.get("graph"))
        c["result_id"] = rid
        if not src.get("plan"):                       # answers not from verified SQL are shown "not yet verified" on dashboards
            from .. import dashbuild
            c["verified"] = dashbuild.verified_sql(db, conn, src["sql"])
        if filters and selection:
            applied = dashfilter.ids_to_filters(res.get("picked_filters") or [], filters)
            c["picked_filters"] = {"applied": applied, "not_applied": [fid for fid in selection if fid not in applied]}
        contracts[rid] = c
        data[rid] = {"columns": res["columns"], "rows": res["rows"], "meta": c["columns"], "graph": res.get("graph")}
    return contracts, data, problems


def _without(spec: dict, missing: set) -> dict:
    """The specification without the components of answers that could not be run for this viewer."""
    spec = dict(spec)
    spec["sections"] = [{**s, "components": [c for c in s.get("components", []) if (c.get("data") or {}).get("result_id") not in missing]}
                        for s in spec.get("sections", [])]
    spec["source_result_ids"] = [r for r in spec.get("source_result_ids", []) if r not in missing]
    return spec


def _report(db: Session, user: User, report_id: int, edit: bool = False) -> Report:
    from .. import reporting
    r = db.get(Report, report_id)
    if not r or r.kind != "bi" or not reporting.can_view(db, user, r):
        raise HTTPException(404, "Report not found")
    if edit and not reporting.can_edit(db, user, r):
        raise HTTPException(403, "You can view this report but not change it.")
    return r


def _hide_foreign_figures(spec: dict, contracts: dict, data: dict) -> int:
    """Statements written by the AI or a person are stored with the report; a figure in one may come from the author's view
    (their access, or the totals the AI was shown). Each viewer sees such a statement only if every figure in it matches
    their own figures, so a filtered viewer never reads someone else's totals. Computed statements are recomputed per
    viewer already. Returns how many statements were hidden."""
    views = [bi_ai.model_view(contracts[rid], data[rid], True) for rid in contracts if rid in data]
    filtered = any((k.get("reporting_context") or {}).get("row_filters_applied") for k in contracts.values())
    return len(bi_ai._check_statements(spec, bi_ai.allowed_numbers(views), ("ai", "user") if filtered else ("ai",)))


def _parse(raw):
    if isinstance(raw, str):
        import json
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            return None
    return raw


CLICK = "click"          # the filter a click on a bar, slice, table row or country makes (never saved with the dashboard)


def _renamed(sql: str, column: str) -> tuple[str | None, str | None]:
    """(table, column) an answer column is a plain rename of (SELECT c.LAND1 AS country -> ("kna1", "LAND1")), else (None, None).
    Read from the answer's own SQL with sqlglot; anything worked out (sums, CASE ...) is not a rename."""
    import sqlglot
    from sqlglot import exp
    try:
        tree = sqlglot.parse_one(sql or "", read="duckdb")
    except Exception:
        return None, None
    sel = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if sel is None:
        return None, None
    tables = {t.alias_or_name.lower(): t.name for t in sel.find_all(exp.Table)}
    for e in sel.expressions:
        if e.alias_or_name.lower() == column.lower():
            inner = e.this if isinstance(e, exp.Alias) else e
            if isinstance(inner, exp.Column):
                return tables.get(inner.table.lower()) if inner.table else (next(iter(tables.values())) if len(tables) == 1 else None), inner.name
    return None, None


def click_filter(db: Session, user: User, sources: dict, rid: str, column: str) -> dict | None:
    """The temporary filter for a click on a value of `column` in answer `rid`: linked, in every data model the dashboard
    uses, to a table its answers read that has a column of that name (names from the schema, never from the browser).
    None when the clicked answer's own data model has no such table (a computed column cannot filter the others)."""
    import re as _re
    src = sources.get(rid)
    if not src or src.get("plan") or not isinstance(column, str) or not bi.IDENT.match(column or ""):
        return None
    renamed = _renamed(src.get("sql") or "", column)
    order = [src["connection_id"]] + [s["connection_id"] for s in sources.values() if s["connection_id"] != src["connection_id"]]
    links = []
    for cid in dict.fromkeys(order):
        conn = db.get(Connection, cid)
        if not conn or conn.company_id != user.company_id or not conn.is_active or conn.db_type == "combined" or not can_use(db, user, conn):
            continue
        text = " ".join(s.get("sql") or "" for s in sources.values() if s["connection_id"] == cid and not s.get("plan"))
        own = cid == src["connection_id"]
        for t in _tables(conn).values():
            bare = t[0].split(".")[-1]
            col = t[1].get(column.lower())
            if own and not col and renamed[1] and (renamed[0] is None or renamed[0].lower() == bare.lower()):
                col = t[1].get(renamed[1].lower())          # the answer renamed a table column (LAND1 AS country)
            if col and _re.search(r"\b" + _re.escape(bare) + r"\b", text, _re.I):
                links.append({"source_id": cid, "table": t[0], "column": col})
                break
        if cid == src["connection_id"] and not links:
            return None
    return {"filter_id": CLICK, "label": column.replace("_", " ").capitalize(), "kind": "values", "multi": True, "links": links[:bi.MAX_FILTER_LINKS]}


def _with_click(db: Session, user: User, spec: dict, sources: dict, raw) -> tuple[dict, object, dict | None]:
    """A click chosen on a dashboard ({"click": {"result_id", "column", "values"}} in the selection) becomes a temporary
    values filter of the spec used for this view, export or refresh. Returns (spec, selection, click shown to the viewer)."""
    raw = _parse(raw)
    if not isinstance(raw, dict) or not isinstance(raw.get(CLICK), dict) or (spec or {}).get("layout") != "dashboard":
        return spec, raw, None
    raw = dict(raw)
    c = raw.pop(CLICK)
    f = click_filter(db, user, sources, c.get("result_id"), c.get("column"))
    if f is None:
        return spec, raw, {"result_id": c.get("result_id"), "column": c.get("column"), "values": c.get("values"), "applied": False,
                           "message": "This column is worked out in the answer, so it cannot filter the rest of the dashboard."}
    spec = {**spec, "filters": [x for x in spec.get("filters") or [] if x.get("filter_id") != CLICK] + [f]}
    raw[CLICK] = {"values": c.get("values")}
    return spec, raw, {"result_id": c["result_id"], "column": c["column"], "label": f["label"], "applied": True}


def _selection(spec: dict, raw) -> tuple[list, dict]:
    """(the dashboard's filters, the viewer's choice cleaned) - the saved defaults when the viewer chose nothing."""
    filters = (spec or {}).get("filters") or [] if (spec or {}).get("layout") == "dashboard" else []
    if not filters:
        return [], {}
    raw = _parse(raw)
    if raw is None:
        raw = {f["filter_id"]: f["default"] for f in filters if f.get("default")}
    return filters, bi.clean_selection(raw, filters)


def _payload(db: Session, user: User, r: Report, spec: dict | None = None, sources: dict | None = None, selection=None) -> dict:
    from .. import reporting
    srcs = sources if sources is not None else (r.sources or {})
    spec, selection, click = _with_click(db, user, spec or r.spec, srcs, selection)
    filters, chosen = _selection(spec, selection)
    if click and click.get("applied"):
        click["values"] = (chosen.get(CLICK) or {}).get("values") or []
    contracts, data, problems = gather_sources(db, user, srcs, filters, chosen)
    clean, errors, warnings = bi.validate(_without(spec, {p["result_id"] for p in problems}), contracts)
    if clean:
        clean = bi_ai.refresh_computed(clean, contracts, data)
        hidden = _hide_foreign_figures(clean, contracts, data)
        if hidden:
            warnings.append(f"{hidden} statement{'s were' if hidden > 1 else ' was'} hidden: {'their' if hidden > 1 else 'its'} figures do not "
                            "match the data you can see (they were written from someone else's view or from older data).")
    changes = column_changes(r.sources or {}, contracts)
    for ch in reversed(changes):
        warnings.insert(0, ch["text"])
    for p in problems:
        warnings.insert(0, f"{p['message']} Its parts are not shown.")
    for e in errors:          # a saved report that no longer fits its data (a column renamed at the source, ...)
        warnings.append("No longer fits the data: " + e)
    if not sees_sql(user):                        # results only: no technical measure definitions on screen, PDF or deck
        for k in contracts.values():
            k["columns"] = [{kk: vv for kk, vv in m.items() if kk != "measure"} for m in k["columns"]]
            k["business_definitions"] = []
    owner = db.get(User, r.owner_id)
    return {"spec": clean, "errors": [], "warnings": warnings, "values": bi.resolve(clean, data) if clean else {},
            "results": {rid: {"contract": contracts[rid], "columns": data[rid]["columns"], "rows": data[rid]["rows"]} for rid in contracts},
            "refreshed_at": now().isoformat(timespec="seconds") + "Z", "valid": bool(clean),
            "problems": problems, "changes": changes, "selection": {k: v for k, v in chosen.items() if k != CLICK}, "click": click,
            "status": "failed" if problems and not contracts else "partial" if problems else "changed" if changes else "ok",
            "report": {"id": r.id, "title": r.title, "version": r.version, "updated_at": r.updated_at.isoformat(),
                       "owner": (owner.name or owner.email) if owner else "", "can_edit": reporting.can_edit(db, user, r),
                       "is_owner": reporting.is_owner(user, r)}}


def column_changes(sources: dict, contracts: dict) -> list[dict]:
    """What changed at the source since the report was saved: columns gone, new, or of another type. The layout is never
    changed because of it; parts that no longer fit are left out and listed."""
    out = []
    for rid, src in sources.items():
        before, k = src.get("columns"), contracts.get(rid)
        if not before or not k:
            continue
        now_cols = {m["name"]: m["data_type"] for m in k["columns"]}
        then = {c["name"]: c["data_type"] for c in before}
        gone = [n for n in then if n not in now_cols]
        new = [n for n in now_cols if n not in then]
        typed = [f"{n} ({then[n]} → {now_cols[n]})" for n in then if n in now_cols and then[n] != now_cols[n]
                 and not {then[n], now_cols[n]} <= {"integer", "decimal"}]
        if gone or new or typed:
            parts = ([f"column{'s' if len(gone) > 1 else ''} {', '.join(gone)} no longer returned"] if gone else []) + \
                    ([f"new column{'s' if len(new) > 1 else ''} {', '.join(new)}"] if new else []) + ([f"changed type: {', '.join(typed)}"] if typed else [])
            out.append({"result_id": rid, "question": src["question"], "gone": gone, "new": new, "changed_type": typed,
                        "text": f"“{src['question']}” changed at the source since the report was saved: {'; '.join(parts)}."})
    return out


def _remember_columns(sources: dict, contracts: dict):
    for rid, k in contracts.items():
        if rid in sources and not sources[rid].get("columns"):
            sources[rid] = {**sources[rid], "columns": [{"name": m["name"], "data_type": m["data_type"]} for m in k["columns"]]}


def _store_version(db: Session, user: User, r: Report, spec: dict, note: str):
    r.version = (r.version or 0) + 1
    r.spec, r.title, r.description, r.updated_at = spec, spec.get("title") or r.title, spec.get("description") or "", now()
    db.add(ReportVersion(report_id=r.id, version=r.version, spec=spec, sources=r.sources, note=note[:300], created_by=user.id))


@router.post("/reports")
def save_new(body: SaveIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Save a generated (or edited) preview as a report. The queries are copied from the person's own answers."""
    ids = body.result_ids or [str(x) for x in body.spec.get("source_result_ids") or []]
    sources = _sources_from_runs(db, user, ids)
    contracts, data, problems = gather_sources(db, user, sources)
    if problems:
        raise HTTPException(400, problems[0]["message"])
    body.spec = dict(body.spec)
    check_links(db, user, body.spec, sources)
    spec, errors, _ = bi.validate(body.spec, contracts)
    spec = bi_ai.refresh_computed(spec, contracts, data) if spec else spec
    if errors:
        raise HTTPException(400, "The report could not be saved: " + " · ".join(errors[:5]))
    _remember_columns(sources, contracts)
    r = Report(company_id=user.company_id, owner_id=user.id, title=spec["title"][:300], description=spec.get("description", ""),
               components=[], kind="bi", sources=sources, version=0)
    db.add(r)
    db.flush()
    _store_version(db, user, r, spec, body.note or "Created with the AI Powered BI Assistant")
    audit(db, request, user, "bi.report_saved", r.title, f"report #{r.id} v{r.version} from {', '.join(sources)}")
    db.commit()
    return {"id": r.id, "version": r.version}


@router.get("/reports/{report_id}")
def open_report(report_id: int, filters: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A saved report, re-run now for this viewer (a dashboard: with the filters they picked, as JSON; else its defaults)."""
    return _payload(db, user, _report(db, user, report_id), selection=filters or None)


@router.post("/reports/{report_id}/preview")
def preview_edit(report_id: int, body: SaveIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The editor's unsaved changes, checked and computed like a saved report (nothing is stored)."""
    r = _report(db, user, report_id, edit=True)
    spec = dict(body.spec)
    warns = check_links(db, user, spec, _with_added(db, user, r, body.result_ids))
    out = _payload(db, user, r, spec, _with_added(db, user, r, body.result_ids), body.selection)
    out["warnings"] = warns + out["warnings"]
    contracts = {rid: v["contract"] for rid, v in out["results"].items()}
    _, errors, _ = bi.validate(body.spec, contracts)
    out["errors"] = errors
    return out


def _with_added(db: Session, user: User, r: Report, ids: list[str]) -> dict:
    """The report's stored queries plus answers the editor adds - copied on the server from the editor's own successful answers,
    never from the browser."""
    new = [x for x in ids or [] if x not in (r.sources or {})]
    return {**(r.sources or {}), **(_sources_from_runs(db, user, new) if new else {})}


@router.put("/reports/{report_id}")
def save_edit(report_id: int, body: SaveIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Save the editor's changes as a new version (checked like a generated report)."""
    r = _report(db, user, report_id, edit=True)
    sources = _with_added(db, user, r, body.result_ids)
    contracts, data, problems = gather_sources(db, user, sources)
    body.spec = dict(body.spec)
    check_links(db, user, body.spec, sources)
    spec, errors, _ = bi.validate(_without(body.spec, {p["result_id"] for p in problems}), contracts)
    spec = bi_ai.refresh_computed(spec, contracts, data) if spec else spec
    if problems:
        raise HTTPException(400, "Some of this report's answers cannot be run with your access, so it cannot be saved by you: "
                                 + problems[0]["message"])
    if errors:
        raise HTTPException(400, "Not saved: " + " · ".join(errors[:5]))
    used = {(cc.get("data") or {}).get("result_id") for sec in spec["sections"] for cc in sec["components"]}
    srcs = {k: v for k, v in sources.items() if k in (r.sources or {}) or k in used}     # answers added in the editor and used
    _remember_columns(srcs, contracts)            # older reports learn their columns on their first edit
    r.sources = srcs
    _store_version(db, user, r, spec, body.note or "Edited")
    audit(db, request, user, "bi.report_edited", r.title, f"report #{r.id} v{r.version}")
    db.commit()
    return _payload(db, user, r)


@router.get("/reports/{report_id}/versions")
def versions(report_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from sqlalchemy import select
    r = _report(db, user, report_id)
    names = {u.id: u.name or u.email for u in db.scalars(select(User).where(User.company_id == user.company_id))}
    return [{"version": v.version, "note": v.note, "by": names.get(v.created_by, ""), "at": v.created_at.isoformat(),
             "title": v.spec.get("title", ""), "current": v.version == r.version}
            for v in db.scalars(select(ReportVersion).where(ReportVersion.report_id == r.id).order_by(ReportVersion.version.desc()))]


@router.post("/reports/{report_id}/versions/{version}/restore")
def restore(report_id: int, version: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Bring back an earlier version - as a new version, so nothing is lost."""
    from sqlalchemy import select
    r = _report(db, user, report_id, edit=True)
    v = db.scalar(select(ReportVersion).where(ReportVersion.report_id == r.id, ReportVersion.version == version))
    if not v:
        raise HTTPException(404, "Version not found")
    r.sources = v.sources
    _store_version(db, user, r, v.spec, f"Restored version {version}")
    audit(db, request, user, "bi.report_restored", r.title, f"report #{r.id}: version {version} restored as v{r.version}")
    db.commit()
    return _payload(db, user, r)


@router.post("/reports/{report_id}/duplicate")
def duplicate(report_id: int, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A copy owned by the person duplicating it; it still re-runs with each viewer's own access."""
    r = _report(db, user, report_id)
    copy = Report(company_id=user.company_id, owner_id=user.id, title=f"{r.title} (copy)"[:300], description=r.description,
                  components=[], kind="bi", sources=r.sources, version=0)
    db.add(copy)
    db.flush()
    _store_version(db, user, copy, {**r.spec, "title": copy.title}, f"Copied from report #{r.id} version {r.version}")
    audit(db, request, user, "bi.report_duplicated", copy.title, f"report #{copy.id} from #{r.id}")
    db.commit()
    return {"id": copy.id}


@router.post("/reports/{report_id}/regenerate-section")
def regenerate_section(report_id: int, body: SectionIn, request: Request, user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    """Ask the AI for a new version of one section (its answers only). Returned for the editor; saved only with Save."""
    from .chat import _pick_model
    r = _report(db, user, report_id, edit=True)
    sec = next((s for s in body.spec.get("sections", []) if s.get("section_id") == body.section_id), None)
    if not sec:
        raise HTTPException(404, "Section not found")
    rids = list(dict.fromkeys((c.get("data") or {}).get("result_id") for c in sec.get("components", []) if (c.get("data") or {}).get("result_id")))
    rids = [x for x in rids if x in (r.sources or {})]
    if not rids:
        raise HTTPException(400, "This section shows no answers, so there is nothing to regenerate.")
    model = _pick_model(db, user, body.model_id)
    contracts, data, problems = gather_sources(db, user, {k: r.sources[k] for k in rids})
    if not contracts:
        raise HTTPException(400, problems[0]["message"] if problems else "Nothing could be run.")
    cfg = get_settings(db, user.company_id)
    try:
        out = bi_ai.generate(model, contracts, data, {"title": body.spec.get("title"), "audience": body.spec.get("audience")},
                             bool(cfg["bi_ai_sees_totals"]))
    except llm.LLMError as e:
        raise HTTPException(502, f"The AI model could not write the section: {e}")
    taken = {c.get("component_id") for s in body.spec.get("sections", []) if s is not sec for c in s.get("components", [])}
    comps, rename = [], {}
    for s in out["spec"].get("sections", []):
        for c in s["components"]:
            cid = c["component_id"]
            while cid in taken:
                cid = (cid[:37] + "_n" + str(len(taken) % 10))
            taken.add(cid)
            rename[c["component_id"]] = cid
            comps.append({**c, "component_id": cid})
    for c in comps:             # statements keep pointing at the (renamed) components they are based on
        if c.get("items"):
            c["items"] = [{**it, "evidence": [rename.get(e, e) for e in it["evidence"]]} for it in c["items"]]
    for i, c in enumerate(comps):
        c["layout"] = {**c["layout"], "order": i}
    audit(db, request, user, "bi.section_regenerated", r.title, f"report #{r.id} section {body.section_id} · {out['log']['mode']} · {out['log']['calls']} calls")
    db.commit()
    return {"section": {**sec, "components": comps}, "warnings": out["warnings"], "errors": out["errors"]}


# ---- step 4: refresh with change reporting, refresh history, PDF and table exports -------------------------------------------
@router.post("/reports/{report_id}/refresh")
def refresh(report_id: int, request: Request, filters: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Re-run every answer now for this viewer, report what failed or changed at the source, and keep it in the history."""
    r = _report(db, user, report_id)
    out = _payload(db, user, r, selection=filters or None)
    details = {"failed": [{"question": (r.sources or {}).get(p["result_id"], {}).get("question", p["result_id"]), "message": p["message"]}
                          for p in out["problems"]],
               "changed": [{k: ch[k] for k in ("question", "gone", "new", "changed_type")} for ch in out["changes"]],
               "answers": len(r.sources or {})}
    db.add(ReportRefresh(report_id=r.id, by=user.id, status=out["status"], details=details))
    audit(db, request, user, "bi.report_refreshed", r.title,
          f"report #{r.id}: {out['status']} · {len(details['failed'])} failed · {len(details['changed'])} changed")
    db.commit()
    out["refreshes"] = refreshes(report_id, user, db)
    return out


@router.get("/reports/{report_id}/refreshes")
def refreshes(report_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    from sqlalchemy import select
    r = _report(db, user, report_id)
    names = {u.id: u.name or u.email for u in db.scalars(select(User).where(User.company_id == user.company_id))}
    return [{"at": x.at.isoformat(), "by": names.get(x.by, ""), "status": x.status, "details": x.details}
            for x in db.scalars(select(ReportRefresh).where(ReportRefresh.report_id == r.id).order_by(ReportRefresh.id.desc()).limit(50))]


def _file_name(title: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", title)[:60].strip("-") or "report"


@router.get("/reports/{report_id}/pdf")
def pdf(report_id: int, request: Request, appendix: bool = False, filters: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The report as a PDF, built on the server from the viewer's own refreshed data; the appendix only when asked for."""
    from fastapi.responses import Response
    from .. import bi_pdf
    from .companies import logo_path
    r = _report(db, user, report_id)
    out = _payload(db, user, r, selection=filters or None)
    if not out["spec"] or not out["spec"].get("sections"):
        raise HTTPException(400, "There is nothing in this report that you can see, so no PDF was made.")
    try:
        data = bi_pdf.build(out, user.name or user.email, logo_path(db, r.company_id), appendix)
    except Exception as e:
        audit(db, request, user, "bi.report_export_failed", r.title, f"report #{r.id} pdf: {type(e).__name__}")
        db.commit()
        raise HTTPException(500, "The PDF could not be made. Try again; if it keeps failing, tell your administrator.")
    audit(db, request, user, "bi.report_exported", r.title, f"report #{r.id} v{r.version} pdf{' with appendix' if appendix else ''} · {out['status']}")
    db.commit()
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{_file_name(r.title)}.pdf"'})


@router.get("/reports/{report_id}/pptx")
def pptx(report_id: int, request: Request, appendix: bool = False, outline: bool = False, filters: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The report as a PowerPoint deck, built on the server from the viewer's own refreshed data (company template if set)."""
    from fastapi.responses import Response
    try:
        from .. import bi_pptx
    except ImportError:            # python-pptx not installed
        return Response("PowerPoint export is not available yet: the python-pptx package is not installed on the server.\n\n"
                        "On the server, run:  py -3.14 -m pip install -r requirements.txt\nthen restart AskData.",
                        status_code=503, media_type="text/plain; charset=utf-8")
    from ..models import Company
    from .companies import logo_path, template_path
    r = _report(db, user, report_id)
    out = _payload(db, user, r, selection=filters or None)
    if not out["spec"] or not out["spec"].get("sections"):
        raise HTTPException(400, "There is nothing in this report that you can see, so no deck was made.")
    company = db.get(Company, r.company_id) if r.company_id else None
    tpl = template_path(db, r.company_id)
    try:
        args = (out, user.name or user.email, company.name if company else "", logo_path(db, r.company_id), str(tpl) if tpl else None, appendix)
        if outline:                # the preview before downloading: the slides of exactly this deck, nothing saved
            return {"slides": bi_pptx.outline(*args), "appendix": appendix}
        data = bi_pptx.build(*args)
    except Exception as e:
        log.exception("PowerPoint of report %s failed", r.id)
        audit(db, request, user, "bi.report_export_failed", r.title, f"report #{r.id} pptx: {type(e).__name__}")
        db.commit()
        raise HTTPException(500, "The PowerPoint could not be made. Try again; if it keeps failing, tell your administrator.")
    audit(db, request, user, "bi.report_exported", r.title, f"report #{r.id} v{r.version} pptx{' with appendix' if appendix else ''} · {out['status']}")
    db.commit()
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    headers={"Content-Disposition": f'attachment; filename="{_file_name(r.title)}.pptx"'})


def report_pdf(db: Session, viewer: User, r: Report) -> tuple[bytes, list[str]]:
    """The PDF of an AI report for one person, with their own access (scheduled runs and saved copies), and short notes on
    what failed or changed. Each scheduled run is also kept in the refresh history."""
    from .. import bi_pdf
    from .companies import logo_path
    out = _payload(db, viewer, r)
    if not out["results"] or not out["spec"] or not out["spec"].get("sections"):
        raise RuntimeError(f"{viewer.name or viewer.email} cannot see anything in this report (no access to its data models).")
    notes = ([f"{len(out['problems'])} answer(s) could not be run."] if out["problems"] else []) + \
            ([f"{len(out['changes'])} answer(s) changed at the source."] if out["changes"] else [])
    return bi_pdf.build(out, viewer.name or viewer.email, logo_path(db, r.company_id)), notes


def record_scheduled_refresh(db: Session, owner: User, r: Report):
    """The owner's run of a schedule, kept in the refresh history like a manual refresh."""
    out = _payload(db, owner, r)
    db.add(ReportRefresh(report_id=r.id, by=owner.id, status=out["status"],
                         details={"failed": [{"question": (r.sources or {}).get(p["result_id"], {}).get("question", p["result_id"]), "message": p["message"]}
                                             for p in out["problems"]],
                                  "changed": [{k: ch[k] for k in ("question", "gone", "new", "changed_type")} for ch in out["changes"]],
                                  "answers": len(r.sources or {}), "trigger": "schedule"}))


def _sheet_name(text: str, used: set) -> str:
    base = re.sub(r"[\\/*?:\[\]]", " ", text)[:28].strip() or "Answer"
    name, n = base, 2
    while name.lower() in used:
        name, n = f"{base[:25]} {n}", n + 1
    used.add(name.lower())
    return name


@router.get("/reports/{report_id}/export.xlsx")
def export_xlsx(report_id: int, request: Request, filters: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The underlying tables as the viewer may see them (their filters, masked columns): one sheet per answer + About."""
    import io
    import openpyxl
    from fastapi.responses import StreamingResponse
    from openpyxl.styles import Font
    r = _report(db, user, report_id)
    out = _payload(db, user, r, selection=filters or None)
    wb = openpyxl.Workbook()
    about = wb.active
    about.title = "About"
    for row in (("Report", r.title), ("Version", r.version), ("Refreshed (UTC)", out["refreshed_at"]), ("For", user.name or user.email),
                ("Made with", "AI Powered BI Assistant - figures computed from the data, re-run with your access"),
                *((("Note", bi.ILLUSTRATIVE),) if bi.illustrative(out["results"]) else ())):
        about.append(row)
    about.append([])
    about.append(["Sheet", "Question", "Data model", "Period", "Rows", "Row limit reached", "Data filters applied"])
    for cell in about[about.max_row]:
        cell.font = Font(bold=True)
    used = {"about"}
    for rid, res in out["results"].items():
        k = res["contract"]
        name = _sheet_name(k["question"], used)
        rc = k["reporting_context"]
        about.append([name, k["question"], k["data_source"]["source_name"], f"{rc.get('start') or ''} - {rc.get('end') or ''}".strip(" -"),
                      k["row_count"], "yes" if k["truncated"] else "no", "yes" if rc.get("row_filters_applied") else "no"])
        ws = wb.create_sheet(name)
        ws.append([m["label"] for m in k["columns"]])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        for row in res["rows"]:
            ws.append([graphtext.text(v) for v in row])
        ws.freeze_panes = "A2"
    if out["warnings"]:
        about.append([])
        for w in out["warnings"]:
            about.append(["Note", w])
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    audit(db, request, user, "bi.report_exported", r.title, f"report #{r.id} v{r.version} xlsx · {len(out['results'])} tables")
    db.commit()
    return StreamingResponse(buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": f'attachment; filename="{_file_name(r.title)}.xlsx"'})


@router.get("/reports/{report_id}/export.csv")
def export_csv(report_id: int, result: str, request: Request, filters: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    """One underlying table as CSV (the viewer's own view of it)."""
    import csv
    import io
    from fastapi.responses import Response
    r = _report(db, user, report_id)
    out = _payload(db, user, r, selection=filters or None)
    res = out["results"].get(result)
    if not res:
        raise HTTPException(404, "That table is not part of this report, or you cannot see it.")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([m["label"] for m in res["contract"]["columns"]])
    w.writerows([[graphtext.text(v) for v in row] for row in res["rows"]])
    audit(db, request, user, "bi.report_exported", r.title, f"report #{r.id} csv {result}")
    db.commit()
    return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="report-{r.id}-{result}.csv"'})


# ---- dashboards: filters linked to data models ------------------------------------------------------------------------------
def _tables(conn: Connection) -> dict:
    """{lower-case table name: (table name as the schema lists it, {lower-case column: column name})} of a data model."""
    from .. import graph
    out = {}
    for key, t in graph.tables_of(conn).items():          # the full name and, when unambiguous, the bare name
        out[key] = (connectors.table_fqn(t), {c["name"].lower(): c["name"] for c in t["columns"]})
    return out


def check_links(db: Session, user: User, spec: dict, sources: dict) -> list[str]:
    """Keep only filter links to a data model this report uses (and the viewer may use), and to a table and column its
    schema has; names are taken from the schema. Returns what was dropped, in words."""
    if spec.get("layout") != "dashboard" or not isinstance(spec.get("filters"), list):
        return []
    used = {s["connection_id"] for s in sources.values()}
    warns, out = [], []
    for f in spec["filters"]:
        if not isinstance(f, dict) or f.get("filter_id") == CLICK:      # a click filter is never saved
            continue
        links = []
        for ln in f.get("links") or []:
            conn = db.get(Connection, ln.get("source_id")) if isinstance(ln, dict) and isinstance(ln.get("source_id"), int) else None
            if not conn or conn.id not in used or conn.company_id != user.company_id or not can_use(db, user, conn) or conn.db_type == "combined":
                warns.append(f"Filter “{f.get('label', '')}”: a link to a data model this dashboard does not use was dropped.")
                continue
            t = _tables(conn).get(str(ln.get("table", "")).lower())
            col = t and t[1].get(str(ln.get("column", "")).lower())
            if not col:
                warns.append(f"Filter “{f.get('label', '')}”: {ln.get('table')}.{ln.get('column')} is not in {conn.name} - link dropped.")
                continue
            links.append({"source_id": conn.id, "table": t[0], "column": col})
        out.append({**f, "links": links})
    spec["filters"] = out
    return warns


@router.get("/columns")
def columns(source_ids: str, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Tables and columns of the given data models (names and types only), for linking dashboard filters."""
    out = []
    for sid in dict.fromkeys(x for x in source_ids.split(",") if x.strip().isdigit()):
        conn = db.get(Connection, int(sid))
        if not conn or conn.company_id != user.company_id or not can_use(db, user, conn) or conn.db_type == "combined":
            continue
        from .. import graph
        unique = {connectors.table_fqn(t): t for t in graph.tables_of(conn).values()}       # fqn and bare names point at one table
        tables = [{"table": name, "columns": [{"name": c["name"], "type": c.get("type", "")} for c in t["columns"]]} for name, t in unique.items()]
        out.append({"source_id": conn.id, "source_name": conn.name, "tables": sorted(tables, key=lambda x: x["table"].lower())})
    return out


class FilterValuesIn(BaseModel):
    kind: str = "values"
    links: list[dict]


@router.post("/filter-values")
def filter_values(body: FilterValuesIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """The values a dashboard filter offers: the distinct values (or years) of its linked columns, read with the viewer's
    own access - a filtered viewer sees only the values they may see. At most 500."""
    from .. import dashfilter
    cfg = get_settings(db, user.company_id)
    values, problems, more = set(), [], False
    for ln in body.links[:bi.MAX_FILTER_LINKS]:
        conn = db.get(Connection, ln.get("source_id")) if isinstance(ln.get("source_id"), int) else None
        if not conn or conn.company_id != user.company_id or not conn.is_active or not can_use(db, user, conn) or conn.db_type == "combined":
            continue
        t = _tables(conn).get(str(ln.get("table", "")).lower())
        col = t and t[1].get(str(ln.get("column", "")).lower())
        if not col:
            problems.append(f"{ln.get('table')}.{ln.get('column')} is not in {conn.name}.")
            continue
        try:
            res = engine.run_sql(db, conn, dashfilter.values_sql({"table": t[0], "column": col}, body.kind, conn.db_type), cfg, user)
        except (sqlguard.SQLBlocked, connectors.ConnectorError) as e:
            problems.append(f"{conn.name}: {e}")
            continue
        more = more or len(res["rows"]) > 500
        for (v,) in res["rows"][:500]:
            if v is not None:
                values.add(int(v) if body.kind == "year" and isinstance(v, float) else v)
    ordered = sorted(values, key=lambda v: (isinstance(v, str), v if not isinstance(v, str) else v.lower()))
    return {"values": ordered[:500], "more": more or len(ordered) > 500, "problems": problems}



class DashboardIn(BaseModel):
    result_ids: list[str]
    title: str = ""
    theme: str = "ocean"
    visuals: dict = {}               # {result_id: kpi|trend|bar|donut|table} - how the person wants an answer shown


class DashboardPlanIn(BaseModel):
    goal: str
    connection_ids: list[int]
    model_id: int | None = None


class DashboardBuildIn(BaseModel):
    items: list[dict]                 # [{question, connection_id, visual}] as reviewed by the person
    title: str = ""
    theme: str = "ocean"
    model_id: int | None = None


def _dash_conns(db: Session, user: User, ids: list[int]) -> dict:
    out = {}
    for cid in ids[:6]:
        c = db.get(Connection, cid)
        if not c or c.company_id != user.company_id or not c.is_active or not can_use(db, user, c):
            raise HTTPException(404, "Data model not found")
        if c.db_type == "combined":
            raise HTTPException(400, f"{c.name} is a combined data model; choose its data models instead.")
        out[c.id] = c
    if not out:
        raise HTTPException(400, "Choose at least one data model.")
    return out


@router.post("/dashboard-plan")
def dashboard_plan(body: DashboardPlanIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """What a dashboard for this description should show: questions proposed by the AI from names and training only (no data),
    verified ones marked. Nothing is run or saved; the person reviews the list."""
    from .. import dashbuild
    from .chat import _pick_model
    if len(body.goal.strip()) < 5:
        raise HTTPException(400, "Describe what you want to analyse, for example “Product analysis and inventory turnover”.")
    conns = _dash_conns(db, user, body.connection_ids)
    model = _pick_model(db, user, body.model_id)
    out = dashbuild.plan(db, user, body.goal, list(conns.values()), model)
    audit(db, request, user, "bi.dashboard_planned", body.goal[:200], f"{len(out['items'])} question(s) · {dashbuild.PROMPT_VERSION}")
    db.commit()
    return out


@router.post("/dashboard-build")
def dashboard_build(body: DashboardBuildIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Answer the reviewed questions (verified SQL where there is one, else the normal ask pipeline with the person's access)
    and lay them out as a first dashboard with suggested filters. The answers are kept in a chat; the dashboard is saved
    only when the person saves it."""
    from .. import dashbuild
    from .chat import _pick_model
    items = [it for it in body.items if isinstance(it, dict)][:dashbuild.MAX_ITEMS]
    if not items:
        raise HTTPException(400, "Tick at least one question.")
    conns = _dash_conns(db, user, list(dict.fromkeys(int(it.get("connection_id") or 0) for it in items)))
    model = _pick_model(db, user, body.model_id)
    title = (body.title or "Dashboard").strip()[:120]
    ids, problems = dashbuild.build(db, user, items, conns, model, get_settings(db, user.company_id), title)
    db.commit()
    if not ids:
        raise HTTPException(400, "None of the questions could be answered: " + "; ".join(p["message"] for p in problems[:3]))
    draft = _draft(db, user, DashboardIn(result_ids=[rid for rid, _ in ids], title=title, theme=body.theme), dict(ids))
    audit(db, request, user, "bi.dashboard_built", title, f"{len(ids)} answer(s), {len(problems)} not answered")
    db.commit()
    return {**draft, "problems": problems}


@router.post("/dashboard-draft")
def dashboard_draft(body: DashboardIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """A first dashboard from the person's own answers (pages, KPI cards with trends, charts, tables) with suggested
    filters already linked to each data model. Nothing is saved: the editor shows it and saves it as a report."""
    return _draft(db, user, body, body.visuals or {})


def _draft(db: Session, user: User, body: DashboardIn, visuals: dict) -> dict:
    from .. import bi_layout, graph
    sources = _sources_from_runs(db, user, body.result_ids[:MAX_RESULTS])
    contracts, data, problems = gather_sources(db, user, sources)
    if problems:
        raise HTTPException(400, problems[0]["message"])

    def tables_of(cid):
        conn = db.get(Connection, cid)
        out = {}
        for key, t in graph.tables_of(conn).items():
            out[key] = (connectors.table_fqn(t), {c["name"].lower(): c["name"] for c in t["columns"]},
                        {c["name"].lower(): str(c.get("type", "")) for c in t["columns"]})
        return out
    from .. import dashbuild
    spec = bi_layout.dashboard(contracts, body.title, body.theme if body.theme in bi.THEMES else "ocean",
                               dashbuild.visuals_for(contracts, visuals or {}))
    sql_sources = {rid: sc for rid, sc in sources.items() if (db.get(Connection, sc["connection_id"]) or Connection()).db_type != "neo4j"}   # dashboard filters are SQL
    spec["filters"] = bi_layout.suggest_filters(sql_sources, contracts, tables_of)
    check_links(db, user, spec, sources)
    clean, errors, warnings = bi.validate(spec, contracts)
    return {"spec": clean, "errors": errors, "warnings": warnings, "result_ids": list(sources)}
