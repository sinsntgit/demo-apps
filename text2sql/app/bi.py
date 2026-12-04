"""The BI reporting layer (step 1): the result contract, the report specification v1.0, its validator, and the server-side
computation of every figure a report shows.

- `contract(run, conn, ...)` describes one answered question in a standard way: question, status, time, data model,
  reporting period (from the SQL's date filters or the result's dates), currency (the data model's setting), each column's
  data type and meaning (time, category, identifier, currency, quantity, percentage, number), nulls, row count, truncation,
  and the business definitions from training that name its columns. SQL only for people who may see SQL.
- `validate(spec, results)` checks a report specification against the selected, authorised results: known schema version,
  allowlisted component types and properties, unique ids, existing columns, charts the data can support, no mixed
  currencies, no summed rates, layout and formatting from fixed lists, narrative that points to its evidence, and no HTML,
  scripts, links or SQL in any text. Unknown properties are dropped with a warning; a component with an error is removed and
  the error reported - nothing unchecked is ever rendered.
- `resolve(spec, results)` computes what each component shows (KPI values, comparisons, table totals) from the rows on the
  server. The AI never supplies a number.
"""
import re
from datetime import date

import sqlglot
from sqlglot import exp

from . import graphtext, summarize

SPEC_VERSION = "1.0"
SPANS = (3, 4, 6, 8, 12)                 # of a 12-column grid
KPI_NARROW = 2                           # a KPI card may also take 1/6 (six in a row on a dashboard)
NUMBER_STYLES = ("plain", "compact", "currency", "percent")
DATE_STYLES = ("day", "month", "quarter", "year")
AGGREGATIONS = ("none", "sum", "avg", "min", "max", "count", "latest")
KPI_DETAILS = ("period", "change", "definition", "source", "notes")    # what a KPI card shows under its figure (all by default)
KPI_ICONS = ("sales", "target", "profit", "percent", "money", "orders", "customers", "units", "time", "alert", "growth", "stock")
MAX_PAGES, MAX_FILTERS, MAX_FILTER_LINKS = 8, 6, 12
FILTER_KINDS = ("values", "year", "date_range")       # a list to tick, years, or a from-to date range
KINDS = ("fact", "interpretation", "recommendation")
MAX_SERIES, MAX_DONUT, MAX_TABLE_ROWS = 8, 8, 500
ID = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
UNSAFE = re.compile(r"<\s*[a-z/!?]|javascript:|vbscript:|data:\w+/|https?://|www\.|\bon[a-z]+\s*=|url\s*\(|\bselect\b.+\bfrom\b|"
                    r"\b(insert|update|delete)\b.+\b(into|set|from)\b", re.I | re.S)

_CURRENCY_WORDS = re.compile(r"(amount|amt|sales|revenue|turnover|value|cost|cogs|price|profit|margin_amount|balance|spend|"
                             r"receivable|payable|outstanding|overdue|netwr|dmbtr|wrbtr|income|expense|budget|target_value|"
                             r"invoice_total|gross|net\b|_net|net_|credit_limit|over_limit|collected|exposure)", re.I)
_PERCENT_WORDS = re.compile(r"(pct|percent|percentage|share|margin(?!_amount)|rate|ratio|conversion)", re.I)
_PERIOD_WORDS = re.compile(r"(growth|yoy|mom)", re.I)              # a percentage only when the name does not say it is an amount
_AMOUNT_WORDS = re.compile(r"(change|diff|delta|amount|value|abs)", re.I)   # yoy_change = 912,506.68 is an amount, not 912,506.7%
_QUANTITY_WORDS = re.compile(r"(count|qty|quantity|units|orders|invoices|tickets|customers|items|lines|number_of|num_|n_)", re.I)
_ID_WORDS = re.compile(r"(?:^|_)(id|code|no|nr|number|key|sku|kunnr|vbeln|matnr|belnr)$", re.I)
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}")
_CHANGE_WORDS = re.compile(r"(change|delta|diff|difference|variance|points|_pts\b|_vs_)", re.I)     # differences are never added up
_RANGE = re.compile(r"(\d+\s*(-|–|to)\s*\d+|\b(over|above|under|below|more than|less than)\s+\d+|\d+\s*\+|not (yet )?due)", re.I)


# ---- the result contract ------------------------------------------------------------------------------------------------
def _label(name: str) -> str:
    return re.sub(r"\s+", " ", name.replace("_", " ")).strip().capitalize() if name.islower() or "_" in name else name


def column_meta(columns: list[dict], rows: list[list], currency: str = "") -> list[dict]:
    """Data type and meaning of each column, from the same rules the summaries and charts use."""
    cols = summarize.enrich([dict(c) for c in columns])
    time_col = summarize._period_column(cols, rows)
    out = []
    for i, c in enumerate(cols):
        vals = [r[i] for r in rows]
        nulls = sum(v is None for v in vals)
        name, typ = c["name"], c["type"]
        if c.get("masked"):
            sem = "masked"
        elif name == time_col:
            sem = "time"
        elif summarize.is_measure(c):
            if _PERCENT_WORDS.search(name) or (_PERIOD_WORDS.search(name) and not _AMOUNT_WORDS.search(name)):
                sem = "percentage"
            elif currency and _CURRENCY_WORDS.search(name):
                sem = "currency"
            elif _QUANTITY_WORDS.search(name):
                sem = "quantity"
            else:
                sem = "number"
        elif _ID_WORDS.search(name):
            sem = "identifier"
        else:
            sem = "category"
        data_type = {"number": "integer" if all(isinstance(v, int) for v in vals if v is not None) else "decimal",
                     "date": "date", "boolean": "boolean"}.get(typ, "string")
        meta = {"name": name, "label": _label(name), "data_type": data_type, "semantic_type": sem,
                "additive": bool(c.get("additive")) and not _CHANGE_WORDS.search(name) if summarize.is_measure(c) and sem != "masked" else False,
                "nulls": nulls, "distinct": len({str(v) for v in vals if v is not None})}
        if sem in ("currency", "quantity", "percentage", "number") and any(isinstance(v, (int, float)) and v < 0 for v in vals):
            meta["negative"] = True
        texts = [str(v) for v in vals if v is not None]
        if sem == "category" and texts and sum(bool(_RANGE.search(t)) for t in texts) * 2 >= len(texts):
            meta["ranges"] = True            # buckets such as 1-30 days / Over 90 days: they keep the answer's order
        if sem == "currency":
            meta["currency"] = currency
        out.append(meta)
    return out


def _period_from_sql(sql: str, db_type: str) -> tuple[str | None, str | None]:
    """The earliest and latest date literal the query filters on (WHERE / HAVING), if any."""
    from .sqlguard import SQLGLOT_DIALECT
    try:
        tree = sqlglot.parse_one(sql, read=SQLGLOT_DIALECT.get(db_type, "duckdb"))
    except Exception:
        return None, None
    found = []
    for where in list(tree.find_all(exp.Where)) + list(tree.find_all(exp.Having)):
        for lit in where.find_all(exp.Literal):
            if lit.is_string and _ISO_DATE.match(lit.this):
                found.append(lit.this[:10])
    return (min(found), max(found)) if found else (None, None)


def _row_limit(sql: str, db_type: str) -> int | None:
    """The LIMIT / TOP / FETCH FIRST of the outer query ("top 15 customers"), or None. Its rows are a selection, so they are
    never totalled as if they were everything."""
    from .sqlguard import SQLGLOT_DIALECT
    if not sql:
        return None
    try:
        tree = sqlglot.parse_one(sql, read=SQLGLOT_DIALECT.get(db_type, "duckdb"))
    except Exception:
        return None
    lim = tree.args.get("limit") or tree.args.get("fetch")
    n = lim.find(exp.Literal) if lim is not None else None
    try:
        return int(n.this) if n is not None else None
    except (TypeError, ValueError):
        return None


def reporting_period(meta: list[dict], columns: list[dict], rows: list[list], sql: str, db_type: str) -> dict:
    start, end = _period_from_sql(sql, db_type) if sql else (None, None)
    if start:
        return {"start": start, "end": end, "source": "query filter"}
    tcol = next((i for i, m in enumerate(meta) if m["semantic_type"] == "time"), None)
    if tcol is not None:
        vals = sorted(str(r[tcol])[:10] for r in rows if r[tcol] is not None)
        if vals:
            return {"start": vals[0], "end": vals[-1], "source": "dates in the result"}
    return {"start": None, "end": None, "source": None}


def definitions(db, conn_ids: list[int], meta: list[dict], limit: int = 4) -> list[dict]:
    """Approved business notes whose title names one of the result's measures (e.g. 'Net sales' for net_sales)."""
    from sqlalchemy import select
    from .models import TrainingItem
    notes = list(db.scalars(select(TrainingItem).where(TrainingItem.connection_id.in_(conn_ids), TrainingItem.kind == "documentation",
                                                       TrainingItem.status == "approved")))
    out = []
    for m in meta:
        if m["semantic_type"] not in ("currency", "quantity", "percentage", "number"):
            continue
        words = [w for w in re.split(r"[_\W]+", m["name"].lower()) if len(w) >= 3]
        for n in notes:
            if words and all(w in (n.title or "").lower() for w in words):
                out.append({"metric": m["name"], "title": n.title, "definition": n.content[:400]})
                break
        if len(out) >= limit:
            break
    return out


ILLUSTRATIVE = "Illustrative figures: they come from a bundled sample data model whose data is invented for demonstration."


def is_sample(conn) -> bool:
    """A bundled sample data model (named "Sample: ..."): its figures are invented and must be labelled illustrative."""
    return (conn.name or "").startswith("Sample:")


def illustrative(results: dict) -> bool:
    """Does any answer of a report come from a sample data model?"""
    return any((r.get("contract") or r).get("data_source", {}).get("illustrative") for r in results.values())


def graph_summary(graph: dict | None) -> dict | None:
    """What a graph answer holds, by name and count only (the AI may be told this, never the properties)."""
    if not graph or not graph.get("nodes"):
        return None
    return {"nodes": len(graph["nodes"]), "relationships": len(graph.get("rels") or []), "truncated": bool(graph.get("truncated")),
            "node_types": sorted({l for n in graph["nodes"] for l in (n.get("labels") or [])}),
            "relationship_types": sorted({r["type"] for r in graph.get("rels") or []})}


def contract(db, run, conn, columns: list[dict], rows: list[list], truncated: bool, with_sql: bool,
             filters_applied: int = 0, graph: dict | None = None) -> dict:
    """The standard description of one answered question (see the module docstring)."""
    from . import matching
    currency = conn.currency or ""
    member_ids = [conn.id]
    sample = is_sample(conn)
    if conn.db_type == "combined":
        ms = [c for _, c in matching.members(db, conn)]
        sample = sample or any(is_sample(c) for c in ms)
        member_ids = [c.id for c in ms] + [conn.id]
        codes = {c.currency or "" for c in ms}
        currency = currency or (codes.pop() if len(codes) == 1 else "")
    meta = column_meta(columns, rows, currency)
    if conn.db_type == "neo4j":                  # a column of nodes / relationships is neither a category nor a figure
        for i, m in enumerate(meta):
            if any(graphtext.is_graph_cell(r[i]) for r in rows[:20]):
                m.update(semantic_type="graph", additive=False, data_type="string")
                m.pop("ranges", None)
    from . import measures
    meta = measures.apply_to_columns(db, member_ids, meta)        # approved definitions decide how figures may be added up
    sql = run.final_sql or ""
    out = {"query_id": f"q{run.id}", "result_id": f"r{run.id}", "run_id": run.id, "question": run.question,
           "execution_status": run.status, "executed_at": run.created_at.isoformat(timespec="seconds") + "Z",
           "data_source": {"source_id": conn.id, "source_name": conn.name, "combined": conn.db_type == "combined",
                           "illustrative": sample},
           "reporting_context": {**{k: v for k, v in reporting_period(meta, columns, rows, sql if not run.plan else "", conn.db_type).items()},
                                 "currency": currency or None, "row_filters_applied": filters_applied},
           "columns": meta, "row_count": len(rows), "truncated": bool(truncated), "limit": _row_limit(sql if not run.plan else "", conn.db_type),
           "business_definitions": definitions(db, member_ids, meta)}
    if with_sql:
        out["sql"] = sql
    g = graph_summary(graph)
    if g:
        out["graph"] = g
    return out


# ---- the report specification v1.0 ----------------------------------------------------------------------------------------
COMPONENTS = {
    # type: (allowed keys of "data", needs a result)
    "kpi": ({"result_id", "value_column", "aggregation", "comparison", "sparkline"}, True),
    "line_chart": ({"result_id", "x_column", "series", "split_column"}, True),
    "area_chart": ({"result_id", "x_column", "series"}, True),
    "bar_chart": ({"result_id", "x_column", "series", "orientation", "sort", "limit", "reference_column", "reference_label"}, True),
    "stacked_bar_chart": ({"result_id", "x_column", "split_column", "value_column", "orientation"}, True),
    "donut_chart": ({"result_id", "category_column", "value_column"}, True),
    "map_chart": ({"result_id", "country_column", "value_column"}, True),
    "table": ({"result_id", "columns", "sort_column", "sort", "total_row", "max_rows", "bars"}, True),
    "graph_chart": ({"result_id", "layout"}, True),                # a Neo4j answer drawn as a graph (nodes and relationships)
    "text_insight": (set(), False),
    "executive_summary": (set(), False),
    "recommendations": (set(), False),
    "section_heading": (set(), False),
    "filter_bar": (set(), False),
}
TOP_KEYS = {"schema_version", "report_id", "title", "description", "audience", "reporting_period", "currency", "source_result_ids",
            "theme", "layout", "industry", "sections", "narrative", "warnings", "pages", "filters"}
SECTION_KEYS = {"section_id", "title", "description", "components", "role", "page"}
LAYOUTS = ("standard", "executive", "dashboard")   # executive = the grouped review of bi_layout.py; dashboard = pages + filters
COMPONENT_KEYS = {"component_id", "type", "title", "subtitle", "data", "format", "layout", "text", "items", "kind", "evidence", "alt_text", "source"}
SOURCES = ("computed", "ai", "user")     # who wrote a statement: the server from the data, the AI, or a person
THEMES = ("enterprise_light", "enterprise_dark", "print", "ocean", "earth", "teal", "slate")   # the last four: dashboard colours


class Report:
    """Accumulates the cleaned specification, its errors and warnings."""
    def __init__(self):
        self.errors, self.warnings = [], []

    def err(self, where: str, msg: str):
        self.errors.append(f"{where}: {msg}")

    def warn(self, where: str, msg: str):
        self.warnings.append(f"{where}: {msg}")


def _text(v, limit: int, where: str, r: Report, field: str) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        r.err(where, f"{field} must be text.")
        return ""
    v = v.strip()
    if UNSAFE.search(v):
        r.err(where, f"{field} contains HTML, a script, a link or SQL, which reports do not allow.")
        return ""
    if len(v) > limit:
        r.warn(where, f"{field} shortened to {limit} characters.")
        v = v[:limit]
    return v


def _drop_unknown(d: dict, allowed: set, where: str, r: Report) -> dict:
    extra = sorted(set(d) - allowed)
    if extra:
        r.warn(where, "ignored unsupported properties: " + ", ".join(extra))
    return {k: v for k, v in d.items() if k in allowed}


def _col(res: dict, name, where: str, r: Report, what: str) -> dict | None:
    if not isinstance(name, str) or not name:
        r.err(where, f"{what} is missing.")
        return None
    meta = next((c for c in res["columns"] if c["name"] == name), None) or \
        next((c for c in res["columns"] if c["name"].lower() == name.lower()), None)
    if meta is None:
        r.err(where, f"{what} “{name}” is not a column of {res['result_id']} ({', '.join(c['name'] for c in res['columns'])}).")
    return meta


def _numeric(meta: dict) -> bool:
    return meta["semantic_type"] in ("currency", "quantity", "percentage", "number")


def _items(raw, where: str, r: Report, ids: set, recommendation: bool) -> list[dict]:
    out = []
    for i, it in enumerate(raw if isinstance(raw, list) else [], 1):
        w = f"{where} item {i}"
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict):
            r.err(w, "is not readable.")
            continue
        it = _drop_unknown(it, {"text", "kind", "evidence", "source"}, w, r)
        text = _text(it.get("text"), 600, w, r, "text")
        kind = it.get("kind") or ("recommendation" if recommendation else "fact")
        if kind not in KINDS:
            r.err(w, f"kind must be one of {', '.join(KINDS)}.")
            continue
        if recommendation and kind != "recommendation":
            kind = "recommendation"
        ev = [e for e in (it.get("evidence") or []) if isinstance(e, str)]
        if not text:
            continue
        missing = [e for e in ev if e not in ids]
        if not ev or missing:
            r.err(w, "must point to the components or results it is based on (evidence)" +
                  (f"; unknown: {', '.join(missing)}" if missing else "") + " - removed.")
            continue
        out.append({"text": text, "kind": kind, "evidence": ev, "source": it.get("source") if it.get("source") in SOURCES else "user"})
    return out


def validate(spec, results: dict[str, dict]) -> tuple[dict, list[str], list[str]]:
    """Check a specification against the selected results ({result_id: contract}). Returns (clean spec, errors, warnings).
    The clean spec holds only checked components; errors say what was removed and why."""
    r = Report()
    if not isinstance(spec, dict):
        return {}, ["The report specification is not readable."], []
    if str(spec.get("schema_version")) != SPEC_VERSION:
        return {}, [f"Unsupported schema version “{spec.get('schema_version')}”; this version reads {SPEC_VERSION}."], []
    spec = _drop_unknown(spec, TOP_KEYS, "report", r)
    out = {"schema_version": SPEC_VERSION, "title": _text(spec.get("title"), 200, "report", r, "title") or "Untitled report",
           "description": _text(spec.get("description"), 600, "report", r, "description"),
           "audience": _text(spec.get("audience"), 80, "report", r, "audience"),
           "theme": spec.get("theme") if spec.get("theme") in THEMES else "enterprise_light",
           "layout": spec.get("layout") if spec.get("layout") in LAYOUTS else "standard",
           "industry": spec["industry"] if isinstance(spec.get("industry"), str) and ID.match(spec["industry"]) else ""}
    period = spec.get("reporting_period") if isinstance(spec.get("reporting_period"), dict) else {}
    out["reporting_period"] = {k: str(period[k])[:10] for k in ("start", "end") if isinstance(period.get(k), str) and _ISO_DATE.match(period[k])}
    srcs = spec.get("source_result_ids") or list(results)
    unknown = [s for s in srcs if s not in results]
    if unknown:
        r.err("report", f"refers to results that were not selected or that you may not use: {', '.join(map(str, unknown))}.")
    out["source_result_ids"] = [s for s in srcs if s in results] or list(results)
    currencies = {res["reporting_context"]["currency"] for res in results.values() if res["reporting_context"].get("currency")}
    out["currency"] = currencies.pop() if len(currencies) == 1 else None
    if len({res["reporting_context"]["currency"] for res in results.values() if res["reporting_context"].get("currency")}) > 1:
        r.warn("report", "the selected results are in different currencies; amounts are shown in their own currency and never added up.")

    pages = []
    if out["layout"] == "dashboard":
        for i, p in enumerate(spec.get("pages") if isinstance(spec.get("pages"), list) else [], 1):
            if not isinstance(p, dict) or len(pages) >= MAX_PAGES:
                r.warn("pages", f"page {i} ignored (at most {MAX_PAGES} pages).")
                continue
            pid = p.get("page_id") if isinstance(p.get("page_id"), str) and ID.match(p["page_id"]) else f"page_{i}"
            if any(x["page_id"] == pid for x in pages):
                pid = f"page_{i}"
            pages.append({"page_id": pid, "title": _text(p.get("title"), 60, pid, r, "title") or f"Page {i}"})
        if not pages:
            pages = [{"page_id": "overview", "title": "Overview"}]
        out["pages"] = pages
        out["filters"] = validate_filters(spec.get("filters"), r)
    sections_in = spec.get("sections") if isinstance(spec.get("sections"), list) else []
    narrative = spec.get("narrative") if isinstance(spec.get("narrative"), dict) else {}
    if any(narrative.get(k) for k in ("executive_summary", "observations", "recommendations")):
        extra = []      # the conceptual "narrative" block becomes ordinary components (evidence-checked like the rest)
        if narrative.get("executive_summary"):
            extra.append({"component_id": "executive_summary", "type": "executive_summary", "title": "Executive summary", "items": narrative["executive_summary"]})
        if narrative.get("observations"):
            extra.append({"component_id": "observations", "type": "executive_summary", "title": "Key observations", "items": narrative["observations"]})
        if narrative.get("recommendations"):
            extra.append({"component_id": "recommendations", "type": "recommendations", "title": "Recommendations", "items": narrative["recommendations"]})
        sections_in = sections_in + [{"section_id": "narrative", "title": "Observations and recommendations", "components": extra}]

    seen_ids, sections = set(), []
    all_ids = set(results)
    for s in sections_in:       # collect component ids first, so narrative can point at components in any section
        for c in (s.get("components") or []) if isinstance(s, dict) else []:
            if isinstance(c, dict) and isinstance(c.get("component_id"), str):
                all_ids.add(c["component_id"])
    for si, s in enumerate(sections_in, 1):
        if not isinstance(s, dict):
            r.err(f"section {si}", "is not readable.")
            continue
        s = _drop_unknown(s, SECTION_KEYS, f"section {si}", r)
        sid = s.get("section_id") if isinstance(s.get("section_id"), str) and ID.match(s["section_id"]) else f"section_{si}"
        sec = {"section_id": sid, "title": _text(s.get("title"), 200, sid, r, "title"),
               "description": _text(s.get("description"), 400, sid, r, "description"), "components": [],
               "role": "appendix" if s.get("role") == "appendix" else "main"}
        if pages:
            sec["page"] = s.get("page") if any(p["page_id"] == s.get("page") for p in pages) else pages[0]["page_id"]
        for ci, c in enumerate(s.get("components") or [], 1):
            comp = _component(c, f"{sid} component {ci}", results, r, seen_ids, all_ids)
            if comp:
                sec["components"].append(comp)
        sec["components"].sort(key=lambda c: c["layout"]["order"])
        if sec["components"] or sec["title"]:
            sections.append(sec)
    if not any(sec["components"] for sec in sections):
        r.err("report", "has no components that could be shown.")
    out["sections"] = sections
    return out, r.errors, r.warnings


def _component(c, where: str, results: dict, r: Report, seen: set, all_ids: set) -> dict | None:
    """One checked component, or None. Any text with HTML, a script, a link or SQL removes the whole component."""
    before = len(r.errors)
    out = _component_inner(c, where, results, r, seen, all_ids)
    unsafe = [e for e in r.errors[before:] if "contains HTML, a script, a link or SQL" in e]
    if unsafe:
        if out is not None:
            seen.discard(out["component_id"])
        fields = sorted({e.split(": ", 1)[1].split(" contains")[0] for e in unsafe})
        del r.errors[before:]           # one clear line instead of one per field
        r.err(f"{c.get('component_id', where)} ({c.get('type', '?')})" if isinstance(c, dict) else where,
              f"removed because its {' and '.join(fields)} contain{'s' if len(fields) == 1 else ''} HTML, a script, a link or SQL (unsafe text).")
        return None
    return out


def _component_inner(c, where: str, results: dict, r: Report, seen: set, all_ids: set) -> dict | None:
    if not isinstance(c, dict):
        r.err(where, "is not readable.")
        return None
    typ = c.get("type")
    if typ not in COMPONENTS:
        r.err(where, f"type “{typ}” is not one of the report components ({', '.join(COMPONENTS)}) - removed.")
        return None
    cid = c.get("component_id")
    if not isinstance(cid, str) or not ID.match(cid):
        r.err(where, "component_id must be lower-case letters, digits and _ (up to 40) - removed.")
        return None
    if cid in seen:
        r.err(where, f"component_id “{cid}” is used twice - removed.")
        return None
    where = f"{cid} ({typ})"
    c = _drop_unknown(c, COMPONENT_KEYS, where, r)
    keys, needs = COMPONENTS[typ]
    lay = c.get("layout") if isinstance(c.get("layout"), dict) else {}
    span = lay.get("column_span", 12 if typ not in ("kpi",) else 3)
    order = lay.get("order", 0)
    if (span not in SPANS and not (typ == "kpi" and span == KPI_NARROW)) or not isinstance(order, int) or not 0 <= order <= 1000:
        r.err(where, f"layout must use a column_span of {', '.join(map(str, SPANS))} and an order from 0 to 1000 - removed.")
        return None
    out = {"component_id": cid, "type": typ, "title": _text(c.get("title"), 200, where, r, "title"),
           "subtitle": _text(c.get("subtitle"), 300, where, r, "subtitle"), "layout": {"column_span": span, "order": order}}
    alt = _text(c.get("alt_text"), 400, where, r, "alt_text")
    if alt:
        out["alt_text"] = alt
    fmt = c.get("format") if isinstance(c.get("format"), dict) else {}
    out["format"] = {}
    if fmt:
        fmt = _drop_unknown(fmt, {"number_style", "decimals", "currency", "date_style", "hide", "icon"}, where, r)
        if fmt.get("icon") is not None:
            if fmt["icon"] in KPI_ICONS:
                out["format"]["icon"] = fmt["icon"]
            else:
                r.warn(where, f"icon dropped: use one of {', '.join(KPI_ICONS)}.")
        if fmt.get("hide") is not None:                   # KPI card details left off: period, change, definition, source, notes
            hide = [x for x in fmt["hide"] if x in KPI_DETAILS] if isinstance(fmt["hide"], list) else []
            if hide:
                out["format"]["hide"] = sorted(set(hide))
        if fmt.get("number_style") is not None:
            if fmt["number_style"] not in NUMBER_STYLES:
                r.err(where, f"number_style must be one of {', '.join(NUMBER_STYLES)} - removed.")
                return None
            out["format"]["number_style"] = fmt["number_style"]
        if fmt.get("decimals") is not None:
            if not isinstance(fmt["decimals"], int) or not 0 <= fmt["decimals"] <= 4:
                r.err(where, "decimals must be 0 to 4 - removed.")
                return None
            out["format"]["decimals"] = fmt["decimals"]
        if fmt.get("date_style") is not None:
            if fmt["date_style"] not in DATE_STYLES:
                r.err(where, f"date_style must be one of {', '.join(DATE_STYLES)} - removed.")
                return None
            out["format"]["date_style"] = fmt["date_style"]
    if typ in ("text_insight", "executive_summary", "recommendations"):
        if typ == "text_insight":       # written as text/kind/evidence, or already in the checked form (items)
            raw = (c.get("items") or [])[:1] if c.get("items") else \
                [{"text": c.get("text"), "kind": c.get("kind") or "fact", "evidence": c.get("evidence"), "source": c.get("source")}]
        else:
            raw = c.get("items")
        items = _items(raw, where, r, all_ids - {cid}, typ == "recommendations")
        if not items:
            r.err(where, "has no statement that points to its evidence - removed.")
            return None
        out["items"] = items
        seen.add(cid)
        return out
    if typ == "section_heading":
        out["text"] = _text(c.get("text"), 600, where, r, "text")
        seen.add(cid)
        return out
    if typ == "filter_bar":
        seen.add(cid)
        return out
    data = c.get("data") if isinstance(c.get("data"), dict) else {}
    data = _drop_unknown(data, keys, where, r)
    rid = data.get("result_id")
    res = results.get(rid)
    if res is None:
        r.err(where, f"refers to result “{rid}”, which was not selected or which you may not use - removed.")
        return None
    if res["execution_status"] != "success":
        r.err(where, f"result {rid} did not run successfully - removed.")
        return None
    checker = {"kpi": _kpi, "line_chart": _line, "area_chart": _area, "bar_chart": _bar, "stacked_bar_chart": _stacked, "donut_chart": _donut,
               "map_chart": _map, "table": _table, "graph_chart": _graph}[typ]
    clean = checker(data, res, where, r)
    if clean is None:
        return None
    if out["format"].get("number_style") == "currency":
        meta = [m for m in res["columns"] if m["name"] in _measure_cols(clean)]
        if any(m["semantic_type"] != "currency" for m in meta) or not res["reporting_context"].get("currency"):
            r.warn(where, "currency formatting dropped: the figures are not amounts in a known currency.")
            out["format"]["number_style"] = "compact"
    out["data"] = {"result_id": rid, **clean}
    seen.add(cid)
    return out


def _measure_cols(clean: dict) -> list[str]:
    cols = [clean.get("value_column")] + [s["column"] for s in clean.get("series", [])]
    return [c for c in cols if c]


def _same_unit(metas: list[dict], where: str, r: Report) -> bool:
    kinds = {m["semantic_type"] for m in metas}
    if "percentage" in kinds and len(kinds) > 1:
        r.err(where, "mixes rates/percentages with amounts or counts on one chart - removed (use separate charts).")
        return False
    return True


def _kpi(data, res, where, r):
    m = _col(res, data.get("value_column"), where, r, "value_column")
    if m is None:
        return None
    if not _numeric(m):
        r.err(where, f"“{m['name']}” is not a number, so it cannot be a KPI - removed.")
        return None
    agg = data.get("aggregation") or ("none" if res["row_count"] == 1 else "sum" if m["additive"] else "latest")
    if agg not in AGGREGATIONS:
        r.err(where, f"aggregation must be one of {', '.join(AGGREGATIONS)} - removed.")
        return None
    if agg == "none" and res["row_count"] != 1:
        r.err(where, f"aggregation “none” needs a one-row result; {res['result_id']} has {res['row_count']} rows - removed.")
        return None
    if agg in ("sum", "avg") and not m["additive"]:
        r.err(where, f"“{m['name']}” is a rate, average or price: it cannot be {'added up' if agg == 'sum' else 'averaged across rows'} - removed.")
        return None
    if agg in ("sum", "count", "avg") and res["truncated"]:
        r.err(where, f"{res['result_id']} was cut off at the row limit, so a {agg} over it would be wrong - removed.")
        return None
    time = next((c for c in res["columns"] if c["semantic_type"] == "time"), None)
    if agg == "latest" and time is None:
        r.err(where, "“latest” needs a time column in the result - removed.")
        return None
    comp = data.get("comparison")
    if comp not in (None, "previous_period"):
        r.err(where, "comparison must be “previous_period” or left out - removed.")
        return None
    if comp and time is None:
        r.warn(where, "comparison dropped: the result has no time column to compare periods.")
        comp = None
    spark = bool(data.get("sparkline"))
    if spark and time is None:
        r.warn(where, "small trend chart dropped: the result has no time column.")
        spark = False
    return {"value_column": m["name"], "aggregation": agg, **({"comparison": comp} if comp else {}), **({"sparkline": True} if spark else {})}


def _series(data, res, where, r):
    raw = data.get("series") or []
    if isinstance(raw, str):
        raw = [raw]
    out = []
    for s in raw[:MAX_SERIES + 1]:
        name = s.get("column") if isinstance(s, dict) else s
        m = _col(res, name, where, r, "series column")
        if m is None:
            return None
        if not _numeric(m):
            r.err(where, f"series “{m['name']}” is not a number - removed.")
            return None
        out.append({"column": m["name"], "label": _text(s.get("label"), 80, where, r, "label") if isinstance(s, dict) else ""})
    if not out or len(out) > MAX_SERIES:
        r.err(where, f"needs 1 to {MAX_SERIES} series - removed.")
        return None
    return out if _same_unit([next(c for c in res["columns"] if c["name"] == s["column"]) for s in out], where, r) else None


def _line(data, res, where, r):
    x = _col(res, data.get("x_column"), where, r, "x_column")
    if x is None:
        return None
    if x["semantic_type"] != "time":
        r.err(where, f"a line chart needs time along the bottom; “{x['name']}” is not a date or period - removed (use a bar chart).")
        return None
    series = _series(data, res, where, r)
    if series is None:
        return None
    out = {"x_column": x["name"], "series": series}
    if data.get("split_column"):
        sp = _col(res, data["split_column"], where, r, "split_column")
        if sp is None or sp["semantic_type"] not in ("category", "identifier"):
            r.err(where, "split_column must be a category - removed.")
            return None
        if len(series) > 1:
            r.err(where, "a split chart takes one series - removed.")
            return None
        out["split_column"] = sp["name"]
    return out


def _area(data, res, where, r):
    """A filled line over time: as a line chart, one or more series, never split."""
    clean = _line({k: v for k, v in data.items() if k != "split_column"}, res, where, r)
    if clean and len(clean["series"]) > 1:
        names = [next(c for c in res["columns"] if c["name"] == s["column"]) for s in clean["series"]]
        if not all(m["additive"] for m in names):
            r.warn(where, "stacked areas add up; only the first series is kept because the others cannot be added.")
            clean["series"] = clean["series"][:1]
    return clean


def _bar(data, res, where, r):
    x = _col(res, data.get("x_column"), where, r, "x_column")
    if x is None:
        return None
    if x["semantic_type"] in ("currency", "quantity", "percentage", "number", "masked"):
        r.err(where, f"“{x['name']}” is a measure, not a category - removed.")
        return None
    series = _series(data, res, where, r)
    if series is None:
        return None
    orient = data.get("orientation", "vertical")
    sort = data.get("sort", "none")
    limit = data.get("limit")
    if orient not in ("vertical", "horizontal") or sort not in ("none", "asc", "desc") or \
            (limit is not None and (not isinstance(limit, int) or not 1 <= limit <= 50)):
        r.err(where, "orientation, sort or limit is not allowed - removed.")
        return None
    if x["semantic_type"] == "time" and sort != "none":
        r.warn(where, "sort dropped: periods stay in time order.")
        sort = "none"
    if x.get("ranges") and sort != "none":
        r.warn(where, f"sort dropped: “{x['label']}” are ranges, kept in their natural order.")
        sort = "none"
    if limit and res["truncated"]:
        r.warn(where, "the result was cut off at the row limit; a top-N may miss rows.")
    out = {"x_column": x["name"], "series": series, "orientation": orient, "sort": sort, **({"limit": limit} if limit else {})}
    if data.get("reference_column"):          # a dashed marker per bar: a target, budget or last period, in the same unit
        ref = _col(res, data["reference_column"], where, r, "reference_column")
        if ref is None or not _numeric(ref):
            r.err(where, "reference_column must be a number in the same unit as the bars - removed.")
            return None
        if not _same_unit([next(c for c in res["columns"] if c["name"] == s["column"]) for s in series] + [ref], where, r):
            return None
        out["reference_column"] = ref["name"]
        out["reference_label"] = _text(data.get("reference_label"), 40, where, r, "reference_label") or ref["label"]
    return out


def _stacked(data, res, where, r):
    x = _col(res, data.get("x_column"), where, r, "x_column")
    sp = _col(res, data.get("split_column"), where, r, "split_column")
    v = _col(res, data.get("value_column"), where, r, "value_column")
    if None in (x, sp, v):
        return None
    if sp["semantic_type"] not in ("category", "identifier", "time"):
        r.err(where, "split_column must be a category - removed.")
        return None
    if not _numeric(v) or not v["additive"]:
        r.err(where, f"a stacked chart adds values up; “{v['name']}” cannot be added - removed.")
        return None
    orient = data.get("orientation", "vertical")
    if orient not in ("vertical", "horizontal"):
        r.err(where, "orientation must be vertical or horizontal - removed.")
        return None
    return {"x_column": x["name"], "split_column": sp["name"], "value_column": v["name"], "orientation": orient}


def _donut(data, res, where, r):
    cat = _col(res, data.get("category_column"), where, r, "category_column")
    v = _col(res, data.get("value_column"), where, r, "value_column")
    if None in (cat, v):
        return None
    if not _numeric(v) or not v["additive"]:
        r.err(where, f"a donut shows shares of a total; “{v['name']}” cannot be added up - removed.")
        return None
    if v.get("negative"):
        r.err(where, f"a donut shows shares of a total; “{v['name']}” has negative values - removed (use a bar chart).")
        return None
    if cat["distinct"] > MAX_DONUT:
        r.err(where, f"a donut is only clear with up to {MAX_DONUT} slices; “{cat['name']}” has {cat['distinct']} - removed (use a bar chart).")
        return None
    if res["truncated"]:
        r.err(where, "the result was cut off at the row limit, so shares of the total would be wrong - removed.")
        return None
    return {"category_column": cat["name"], "value_column": v["name"]}


def _map(data, res, where, r):
    """A country map: one colour per country, from a column of country codes or names and a figure."""
    cat = _col(res, data.get("country_column"), where, r, "country_column")
    v = _col(res, data.get("value_column"), where, r, "value_column")
    if None in (cat, v):
        return None
    if cat["semantic_type"] not in ("category", "identifier"):
        r.err(where, f"“{cat['name']}” is not a list of countries - removed.")
        return None
    if not _numeric(v):
        r.err(where, f"“{v['name']}” is not a figure to colour the countries by - removed.")
        return None
    return {"country_column": cat["name"], "value_column": v["name"]}


GRAPH_LAYOUTS = ("force", "rings", "tree", "circle", "grid")


def _graph(data, res, where, r):
    """A graph picture of a Neo4j answer that returned nodes (or paths)."""
    if not res.get("graph"):
        r.err(where, "needs an answer that returned nodes and relationships (a Neo4j query that returns whole nodes) - removed.")
        return None
    lay = data.get("layout")
    return {"layout": lay if lay in GRAPH_LAYOUTS else "force"}


def _table(data, res, where, r):
    names = data.get("columns") or [c["name"] for c in res["columns"]]
    cols = []
    for n in names if isinstance(names, list) else []:
        m = _col(res, n, where, r, "column")
        if m is None:
            return None
        cols.append(m["name"])
    if not cols:
        r.err(where, "has no columns - removed.")
        return None
    out = {"columns": cols, "max_rows": data.get("max_rows") if isinstance(data.get("max_rows"), int) and 1 <= data["max_rows"] <= MAX_TABLE_ROWS else MAX_TABLE_ROWS}   # default: every row
    if data.get("sort_column"):
        m = _col(res, data["sort_column"], where, r, "sort_column")
        if m is None:
            return None
        out["sort_column"], out["sort"] = m["name"], data.get("sort") if data.get("sort") in ("asc", "desc") else "desc"
    if data.get("bars"):                      # numeric columns drawn as bars inside their cells
        bars = []
        for n in data["bars"] if isinstance(data["bars"], list) else []:
            m = next((c for c in res["columns"] if c["name"] == n and c["name"] in cols), None)
            if m is not None and _numeric(m):
                bars.append(m["name"])
            else:
                r.warn(where, f"bars dropped for “{n}”: only number columns of the table can have bars.")
        if bars:
            out["bars"] = bars
    if data.get("total_row"):
        metas = [next(c for c in res["columns"] if c["name"] == n) for n in cols]
        bad = [m["name"] for m in metas if _numeric(m) and not m["additive"]]
        if res["truncated"]:
            r.warn(where, "total row dropped: the result was cut off at the row limit.")
        elif bad:
            r.warn(where, f"total row dropped: {', '.join(bad)} cannot be added up.")
        elif not any(_numeric(m) for m in metas):
            r.warn(where, "total row dropped: nothing to total.")
        else:
            out["total_row"] = True
    return out


# ---- computing what each component shows (server side) ------------------------------------------------------------------
def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def resolve(spec: dict, data: dict[str, dict]) -> dict:
    """{component_id: computed values} for KPIs and table totals, from the live rows
    ({result_id: {"columns", "rows", "meta"}}). Charts and tables are drawn by the same chart/table code as answers."""
    out = {}
    for sec in spec.get("sections", []):
        for c in sec["components"]:
            d = c.get("data") or {}
            res = data.get(d.get("result_id"))
            if not res:
                continue
            names = [m["name"] for m in res["meta"]]
            if c["type"] == "kpi":
                out[c["component_id"]] = kpi_value(d, res["meta"], res["rows"])
                if d.get("sparkline"):
                    out[c["component_id"]]["trend"] = kpi_trend(d, res["meta"], res["rows"])
            elif c["type"] == "graph_chart":
                out[c["component_id"]] = {"graph": res.get("graph")}
            elif c["type"] == "map_chart":
                from . import bi_map
                out[c["component_id"]] = bi_map.values(d, res["meta"], res["rows"])
            elif c["type"] == "table" and d.get("total_row"):
                totals = {}
                for n in d["columns"]:
                    m = res["meta"][names.index(n)]
                    if m["additive"]:
                        vals = [_num(r[names.index(n)]) for r in res["rows"]]
                        totals[n] = round(sum(v for v in vals if v is not None), 6) if any(v is not None for v in vals) else None
                out[c["component_id"]] = {"totals": totals}
    return out


def kpi_value(d: dict, meta: list[dict], rows: list[list]) -> dict:
    """A KPI's value (and, if asked and valid, the previous period's), computed from the rows. Blank values are never
    counted as zero: they are left out and reported."""
    names = [m["name"] for m in meta]
    i = names.index(d["value_column"])
    m = meta[i]
    vals = [_num(r[i]) for r in rows]
    present = [v for v in vals if v is not None]
    out = {"value": None, "blanks": sum(r[i] is None for r in rows), "rows": len(rows)}
    agg = d["aggregation"]
    if agg == "none":
        out["value"] = vals[0] if rows else None
    elif agg == "count":
        out["value"] = len(present)
    elif agg in ("sum", "avg", "min", "max") and present:
        out["value"] = {"sum": sum(present), "avg": sum(present) / len(present), "min": min(present), "max": max(present)}[agg]
    tcol = next((k for k, c in enumerate(meta) if c["semantic_type"] == "time"), None)
    if tcol is not None and (agg == "latest" or d.get("comparison")):
        by: dict[str, list] = {}
        for r in rows:
            if r[tcol] is not None and _num(r[i]) is not None:
                by.setdefault(str(r[tcol]), []).append(_num(r[i]))

        def per(p):          # one value per period: the row itself, or the sum of several rows when the measure adds up
            v = by[p]
            return v[0] if len(v) == 1 else (sum(v) if m["additive"] else None)
        periods = sorted(by)
        if periods:
            if agg == "latest" or d.get("comparison"):
                out["value"], out["period"] = per(periods[-1]), periods[-1]
            if d.get("comparison") and len(periods) >= 2:
                prev = per(periods[-2])
                if prev is not None and out["value"] is not None:
                    out["previous"] = {"value": prev, "period": periods[-2],
                                       "change_pct": round((out["value"] - prev) / abs(prev) * 100, 1) if prev else None}
            if out["value"] is not None and len(periods) >= 2 and m["additive"]:
                before = per(periods[-2])
                if before and before > 0 and 0 <= out["value"] < before / 2:      # e.g. a month that has only just started
                    out["caution"] = (f"The latest period ({periods[-1]}) is less than half of the one before; "
                                      "it may not be complete yet.")
    if isinstance(out["value"], float):
        out["value"] = round(out["value"], 6)
    return out


def kpi_trend(d: dict, meta: list[dict], rows: list[list], points: int = 24) -> list[dict]:
    """The small chart inside a KPI card: one value per period (rows of a period added up only when the measure adds up),
    the last `points` periods, oldest first. Blank values are left out."""
    names = [m["name"] for m in meta]
    i = names.index(d["value_column"])
    t = next((k for k, c in enumerate(meta) if c["semantic_type"] == "time"), None)
    if t is None:
        return []
    by: dict[str, list] = {}
    for r in rows:
        if r[t] is not None and _num(r[i]) is not None:
            by.setdefault(str(r[t]), []).append(_num(r[i]))
    out = []
    for p in sorted(by)[-points:]:
        v = by[p]
        val = v[0] if len(v) == 1 else (sum(v) if meta[i]["additive"] else None)
        if val is not None:
            out.append({"period": p, "value": round(val, 6)})
    return out


def validate_filters(raw, r: "Report") -> list[dict]:
    """Dashboard filters: [{filter_id, label, kind, multi, links: [{source_id, table, column}], default}]. A link says which
    column the filter means in one table of a data model (a Year filter may link several tables of one data model, such as
    invoice dates and credit-note dates); the router checks the table and column against that data model's schema.
    Values chosen later are only ever used as literals."""
    out, seen = [], set()
    for i, f in enumerate(raw if isinstance(raw, list) else [], 1):
        w = f"filter {i}"
        if not isinstance(f, dict) or (len([x for x in out if x["filter_id"] != "click"]) >= MAX_FILTERS and f.get("filter_id") != "click"):
            r.warn(w, f"ignored (at most {MAX_FILTERS} filters).")
            continue
        fid = f.get("filter_id") if isinstance(f.get("filter_id"), str) and ID.match(f["filter_id"]) else f"filter_{i}"
        if fid in seen:
            fid = f"filter_{i}"
        kind = f.get("kind") if f.get("kind") in FILTER_KINDS else "values"
        links = []
        for ln in (f.get("links") if isinstance(f.get("links"), list) else [])[:MAX_FILTER_LINKS]:
            if not isinstance(ln, dict) or not isinstance(ln.get("source_id"), int) or not all(
                    isinstance(ln.get(k), str) and 0 < len(ln[k]) <= 200 and IDENT.match(ln[k]) for k in ("table", "column")):
                r.warn(w, "a link was not readable and was dropped.")
                continue
            if any(x["source_id"] == ln["source_id"] and x["table"].lower() == ln["table"].lower() for x in links):
                r.warn(w, "a table is linked twice; the extra link was dropped.")
                continue
            links.append({"source_id": ln["source_id"], "table": ln["table"], "column": ln["column"]})
        label = _text(f.get("label"), 40, w, r, "label") or (links[0]["column"].replace("_", " ").capitalize() if links else f"Filter {i}")
        default = clean_selection({fid: f.get("default")}, [{"filter_id": fid, "kind": kind, "multi": True}]).get(fid)
        seen.add(fid)
        out.append({"filter_id": fid, "label": label, "kind": kind, "multi": f.get("multi") is not False, "links": links,
                    **({"default": default} if default else {})})
    return out


IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#@ .\-]*$")       # a table or column name as the schema lists it (no quotes)
MAX_CHOSEN = 200


def clean_selection(raw, filters: list[dict]) -> dict:
    """What a viewer chose, cleaned: {filter_id: {"values": [...]}} or {"from": "YYYY-MM-DD", "to": ...} or {"years": [...]}.
    Unknown filters and unreadable values are dropped; nothing here is ever put into SQL except as a literal."""
    out = {}
    if not isinstance(raw, dict):
        return out
    kinds = {f["filter_id"]: f for f in filters}
    for fid, sel in raw.items():
        f = kinds.get(fid)
        if f is None or not isinstance(sel, dict):
            continue
        if f["kind"] == "date_range":
            rng = {k: str(sel[k])[:10] for k in ("from", "to") if isinstance(sel.get(k), str) and _ISO_DATE.match(sel[k])}
            if rng:
                out[fid] = rng
        elif f["kind"] == "year":
            ys = sorted({int(y) for y in (sel.get("years") or []) if str(y).isdigit() and 1900 <= int(y) <= 2200})[:MAX_CHOSEN]
            if ys:
                out[fid] = {"years": ys}
        else:
            vals = []
            for v in (sel.get("values") or [])[:MAX_CHOSEN] if isinstance(sel.get("values"), list) else []:
                if isinstance(v, bool) or not isinstance(v, (str, int, float)):
                    continue
                if isinstance(v, str) and (len(v) > 200 or "\x00" in v):
                    continue
                vals.append(v)
            if vals:
                out[fid] = {"values": list(dict.fromkeys(vals)) if f.get("multi", True) else vals[:1]}
    return out


def filters_text(spec: dict, selection: dict) -> str:
    """The filters a dashboard was seen with, in words, for PDF, PowerPoint and email: "Region: North, East · Year: 2025"."""
    parts = []
    for f in (spec or {}).get("filters") or []:
        sel = (selection or {}).get(f["filter_id"])
        if not sel:
            continue
        if f["kind"] == "date_range":
            text = f"{sel.get('from', '…')} to {sel.get('to', '…')}"
        elif f["kind"] == "year":
            text = ", ".join(map(str, sel["years"]))
        else:
            vals = [str(v) for v in sel["values"]]
            text = ", ".join(vals[:6]) + (f" and {len(vals) - 6} more" if len(vals) > 6 else "")
        parts.append(f"{f['label']}: {text}")
    return " · ".join(parts)


def today() -> str:
    return date.today().isoformat()
