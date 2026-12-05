"""Governed business measures (KPI definitions) of a data model.

A measure is edited as a working copy and takes effect only when approved: the approved copy (`BusinessMeasure.approved`) is what
the AI is told (`prompt_section`), what report figures follow (`apply_to_columns`: a ratio or a non-additive figure is never
summed; a balance is not summed over time) and what people see next to a figure (`for_columns`). Every save, approval and
retirement is kept as a version. Open business decisions ("does net sales deduct returns?") are recorded as assumptions and shown
with the measure wherever it appears: the platform never silently picks one."""
import re

from sqlalchemy import select

from .db import now
from .models import BusinessMeasure, BusinessMeasureVersion, Connection

AGGREGATIONS = {"additive": "can be added up across rows and periods",
                "semi_additive": "a balance: can be added up across customers or categories, never across dates",
                "non_additive": "never added up (averages, prices, counts of distinct items)",
                "ratio": "a ratio: recomputed from its parts, never added up or averaged"}
UNITS = ("currency", "percentage", "quantity", "number", "days")
FIELDS = ("key", "name", "description", "formula", "sql_expression", "columns", "source_fields", "grain", "aggregation", "unit",
          "date_basis", "exclusions", "assumptions", "owner")
KEY = re.compile(r"^[a-z][a-z0-9_]{1,79}$")


def snapshot(m: BusinessMeasure) -> dict:
    return {f: getattr(m, f) for f in FIELDS} | {"version": m.version}


def clean(body: dict) -> dict:
    """Checked fields for a save; raises ValueError with a message for the person."""
    out = {f: body.get(f) for f in FIELDS}
    out["key"] = (out["key"] or "").strip().lower()
    if not KEY.match(out["key"]):
        raise ValueError("The key must start with a letter and use only lower-case letters, digits and _ (for example net_sales).")
    out["name"] = (out["name"] or "").strip()[:200]
    if not out["name"] or not (out["formula"] or "").strip():
        raise ValueError("A measure needs a name and a formula.")
    if out["aggregation"] not in AGGREGATIONS:
        raise ValueError("Choose how the measure may be added up.")
    if out["unit"] not in UNITS:
        raise ValueError("Choose the measure's unit.")
    for f in ("description", "formula", "sql_expression", "exclusions"):
        out[f] = (out[f] or "").strip()[:4000]
    for f in ("grain", "date_basis", "owner"):
        out[f] = (out[f] or "").strip()[:300]
    out["columns"] = sorted({c.strip().lower() for c in (out["columns"] or []) if isinstance(c, str) and c.strip()})[:30]
    out["source_fields"] = [s.strip() for s in (out["source_fields"] or []) if isinstance(s, str) and s.strip()][:30]
    out["assumptions"] = [{"text": str(a.get("text", "")).strip()[:500], "status": "decided" if a.get("status") == "decided" else "open"}
                          for a in (out["assumptions"] or []) if isinstance(a, dict) and str(a.get("text", "")).strip()][:20]
    if out["key"] not in out["columns"]:
        out["columns"] = sorted(set(out["columns"]) | {out["key"]})
    return out


def record(db, m: BusinessMeasure, action: str, user_id, note: str = ""):
    db.add(BusinessMeasureVersion(measure_id=m.id, version=m.version, action=action, snapshot=snapshot(m), note=note[:300], by=user_id))


def approve(db, m: BusinessMeasure, user_id, note: str = ""):
    m.status = "approved"
    m.approved = {**snapshot(m), "approved_by": user_id, "approved_at": now().isoformat(timespec="seconds") + "Z"}
    record(db, m, "approved", user_id, note)


def approved(db, conn_ids) -> list[dict]:
    """The approved copies in force for these data models (retired measures excluded)."""
    ids = list(conn_ids) if isinstance(conn_ids, (list, tuple, set)) else [conn_ids]
    rows = db.scalars(select(BusinessMeasure).where(BusinessMeasure.connection_id.in_(ids), BusinessMeasure.status != "retired",
                                                    BusinessMeasure.approved.is_not(None)).order_by(BusinessMeasure.key))
    return [{**m.approved, "connection_id": m.connection_id, "id": m.id} for m in rows]


def prompt_section(db, conn_id: int) -> str:
    """What the AI is told about the approved measures: definitions only, never figures."""
    ms = approved(db, conn_id)
    if not ms:
        return ""
    conn = db.get(Connection, conn_id)
    cypher = conn is not None and conn.db_type == "neo4j"
    lines = ["## Business measures (approved definitions - use exactly these when the question asks for one; name result columns with the key)"]
    if cypher:
        lines.append("(The Cypher expressions write Label.property for that property of the nodes - or relationships - with that label: match the "
                     "pattern yourself and use your own variable in place of the label.)")
    for m in ms:
        bits = [f"- {m['key']} ({m['name']}): {m['formula']}"]
        if m.get("sql_expression"):
            bits.append(f"  {'Cypher' if cypher else 'SQL'}: {m['sql_expression']}")
        if m.get("date_basis"):
            bits.append(f"  Date basis: {m['date_basis']}")
        if m.get("exclusions"):
            bits.append(f"  Excludes: {m['exclusions']}")
        bits.append(f"  Aggregation: {AGGREGATIONS[m['aggregation']]}")
        open_ = [a["text"] for a in m.get("assumptions", []) if a.get("status") != "decided"]
        if open_:
            bits.append("  Not yet decided (follow the formula above and do not choose otherwise): " + "; ".join(open_))
        lines.append("\n".join(bits))
    return "\n".join(lines)


def _match(ms: list[dict], column: str) -> dict | None:
    c = column.lower()
    return next((m for m in ms if c in [x.lower() for x in m.get("columns", [])] or c == m["key"]), None)


def apply_to_columns(db, conn_ids, meta: list[dict]) -> list[dict]:
    """Attach the approved definition to each result column it describes, and let it decide how the figure may be added up."""
    ms = approved(db, conn_ids)
    if not ms:
        return meta
    has_time = any(m.get("semantic_type") == "time" for m in meta)
    for col in meta:
        m = _match(ms, col["name"])
        if not m:
            continue
        col["measure"] = public(m)
        if m["aggregation"] in ("non_additive", "ratio") or (m["aggregation"] == "semi_additive" and has_time):
            col["additive"] = False
        if m["unit"] == "percentage" and col.get("semantic_type") in ("number", "currency", "quantity"):
            col["semantic_type"] = "percentage"
    return meta


def public(m: dict) -> dict:
    """What viewers see of a definition (no SQL)."""
    return {"key": m["key"], "name": m["name"], "formula": m["formula"], "description": m.get("description", ""),
            "aggregation": m["aggregation"], "unit": m["unit"], "date_basis": m.get("date_basis", ""), "exclusions": m.get("exclusions", ""),
            "grain": m.get("grain", ""), "owner": m.get("owner", ""), "version": m["version"], "approved_at": m.get("approved_at", ""),
            "assumptions": [a for a in m.get("assumptions", []) if a.get("status") != "decided"]}


def for_columns(db, conn_id: int, columns: list[dict]) -> list[dict]:
    """The approved definitions behind an answer's columns, for the 'Definitions' panel of the answer."""
    ms = approved(db, conn_id)
    out, seen = [], set()
    for c in columns or []:
        m = _match(ms, c.get("name", ""))
        if m and m["key"] not in seen:
            seen.add(m["key"])
            out.append(public(m))
    return out


# ---- expression builder: the fields of a data model and the functions its database offers, and a check of a written expression ----
_COMMON = [
    ("Totals", "SUM", "SUM(…)", "Adds up a column"), ("Totals", "COUNT", "COUNT(…)", "Counts rows where the column is not blank"),
    ("Totals", "COUNT DISTINCT", "COUNT(DISTINCT …)", "Counts different values"), ("Totals", "AVG", "AVG(…)", "Average - only for rates and prices"),
    ("Totals", "MIN", "MIN(…)", "Smallest value"), ("Totals", "MAX", "MAX(…)", "Largest value"),
    ("Conditions", "CASE", "CASE WHEN … THEN … ELSE 0 END", "A value that depends on a condition"),
    ("Conditions", "SUM IF", "SUM(CASE WHEN … THEN … ELSE 0 END)", "Adds up only the rows that meet a condition"),
    ("Conditions", "COALESCE", "COALESCE(…, 0)", "Treats a blank as the second value"),
    ("Conditions", "NULLIF", "NULLIF(…, 0)", "Blank instead of zero - for safe division"),
    ("Conditions", "Safe ratio", "100.0 * SUM(…) / NULLIF(SUM(…), 0)", "A percentage that never divides by zero"),
    ("Numbers", "ROUND", "ROUND(…, 2)", "Rounds to 2 decimals"), ("Numbers", "ABS", "ABS(…)", "Drops the minus sign"),
    ("Text", "UPPER", "UPPER(…)", "Capital letters"), ("Text", "TRIM", "TRIM(…)", "Removes spaces at either end"),
]
_DATES = {
    "postgres": [("DATE_TRUNC", "DATE_TRUNC('month', …)", "Start of the month (or 'year', 'quarter', 'week')"),
                 ("EXTRACT", "EXTRACT(YEAR FROM …)", "Year (or MONTH, DAY) of a date"), ("CURRENT_DATE", "CURRENT_DATE", "Today"),
                 ("Days between", "(… - …)", "Number of days between two dates"), ("INTERVAL", "CURRENT_DATE - INTERVAL '30 days'", "30 days ago")],
    "duckdb": [("DATE_TRUNC", "DATE_TRUNC('month', …)", "Start of the month (or 'year', 'quarter', 'week')"),
               ("EXTRACT", "EXTRACT(YEAR FROM …)", "Year (or MONTH, DAY) of a date"), ("CURRENT_DATE", "CURRENT_DATE", "Today"),
               ("DATE_DIFF", "DATE_DIFF('day', …, …)", "Days between two dates"), ("INTERVAL", "CURRENT_DATE - INTERVAL 30 DAY", "30 days ago")],
    "mysql": [("DATE_FORMAT", "DATE_FORMAT(…, '%Y-%m-01')", "Start of the month"), ("YEAR", "YEAR(…)", "Year of a date"),
              ("MONTH", "MONTH(…)", "Month of a date"), ("CURDATE", "CURDATE()", "Today"), ("DATEDIFF", "DATEDIFF(…, …)", "Days between two dates"),
              ("DATE_SUB", "DATE_SUB(CURDATE(), INTERVAL 30 DAY)", "30 days ago")],
    "tsql": [("DATETRUNC", "DATEFROMPARTS(YEAR(…), MONTH(…), 1)", "Start of the month"), ("DATEPART", "DATEPART(year, …)", "Year (or month, day) of a date"),
             ("GETDATE", "CAST(GETDATE() AS date)", "Today"), ("DATEDIFF", "DATEDIFF(day, …, …)", "Days between two dates"),
             ("DATEADD", "DATEADD(day, -30, CAST(GETDATE() AS date))", "30 days ago"), ("ISNULL", "ISNULL(…, 0)", "Treats a blank as 0")],
    "oracle": [("TRUNC", "TRUNC(…, 'MM')", "Start of the month (or 'YYYY', 'Q')"), ("EXTRACT", "EXTRACT(YEAR FROM …)", "Year (or MONTH, DAY) of a date"),
               ("SYSDATE", "TRUNC(SYSDATE)", "Today"), ("Days between", "(… - …)", "Days between two dates"),
               ("ADD_MONTHS", "ADD_MONTHS(TRUNC(SYSDATE), -1)", "A month ago"), ("NVL", "NVL(…, 0)", "Treats a blank as 0")],
    "snowflake": [("DATE_TRUNC", "DATE_TRUNC('month', …)", "Start of the month (or 'year', 'quarter', 'week')"),
                  ("YEAR", "YEAR(…)", "Year of a date"), ("CURRENT_DATE", "CURRENT_DATE()", "Today"),
                  ("DATEDIFF", "DATEDIFF('day', …, …)", "Days between two dates"), ("DATEADD", "DATEADD('day', -30, CURRENT_DATE())", "30 days ago"),
                  ("IFF", "IFF(…, …, 0)", "A value that depends on a condition")],
}


_CYPHER_FUNCS = [
    ("Totals", "sum", "sum(…)", "Adds up a property"), ("Totals", "count", "count(…)", "Counts nodes or relationships (or values that are not blank)"),
    ("Totals", "count DISTINCT", "count(DISTINCT …)", "Counts different values"), ("Totals", "avg", "avg(…)", "Average - only for rates and prices"),
    ("Totals", "min", "min(…)", "Smallest value"), ("Totals", "max", "max(…)", "Largest value"),
    ("Totals", "median", "percentileDisc(…, 0.5)", "The middle value"), ("Totals", "stDev", "stDev(…)", "Standard deviation"),
    ("Conditions", "CASE", "CASE WHEN … THEN … ELSE 0 END", "A value that depends on a condition"),
    ("Conditions", "sum if", "sum(CASE WHEN … THEN 1 ELSE 0 END)", "Counts only the rows that meet a condition"),
    ("Conditions", "coalesce", "coalesce(…, 0)", "Treats a blank as the second value"),
    ("Conditions", "Safe ratio", "100.0 * sum(…) / CASE WHEN sum(…) = 0 THEN null ELSE sum(…) END", "A percentage that never divides by zero (Cypher has no NULLIF)"),
    ("Numbers", "round", "round(…, 2)", "Rounds to 2 decimals"), ("Numbers", "abs", "abs(…)", "Drops the minus sign"),
    ("Numbers", "toFloat", "toFloat(…)", "Makes the value a decimal number"), ("Numbers", "toInteger", "toInteger(…)", "Makes the value a whole number"),
    ("Text", "toUpper", "toUpper(…)", "Capital letters"), ("Text", "trim", "trim(…)", "Removes spaces at either end"),
    ("Dates", "date.truncate", "date.truncate('month', …)", "Start of the month (or 'year', 'quarter', 'week')"), ("Dates", "year", "(…).year", "Year of a date (also .month, .day)"),
    ("Dates", "date()", "date()", "Today"), ("Dates", "duration.inDays", "duration.inDays(…, …).days", "Days between two dates"),
    ("Dates", "30 days ago", "date() - duration({days: 30})", "30 days ago"),
]


def is_graph(conn) -> bool:
    return getattr(conn, "db_type", "") == "neo4j"


def builder(conn) -> dict:
    """What the expression builder offers for this data model: its tables and fields (names and types only) and the functions of
    its database, each with the text inserted at the cursor."""
    from . import connectors
    if is_graph(conn):                                     # a graph: node labels and relationship types with their properties, Cypher functions
        return {"database": "Cypher (Neo4j)", "language": "Cypher",
                "tables": [{"name": t["name"], "columns": [{"name": c["name"], "type": c.get("type") or ""} for c in t["columns"]],
                            "kind": t.get("type") or "node"} for t in (conn.schema_json or {}).get("tables", [])],
                "functions": [{"group": g, "name": n, "insert": i, "help": d} for g, n, i, d in _CYPHER_FUNCS],
                "operators": ["+", "-", "*", "/", "%", "(", ")", "=", "<>", ">", "<", "AND", "OR", "NOT", "IN […]", "IS NULL", "'text'"]}
    dialect = connectors.SQLGLOT_DIALECT.get(conn.db_type, "duckdb")
    funcs = [{"group": g, "name": n, "insert": i, "help": d} for g, n, i, d in _COMMON]
    funcs += [{"group": "Dates", "name": n, "insert": i, "help": d} for n, i, d in _DATES.get(dialect, _DATES["duckdb"])]
    if dialect == "tsql":                                   # T-SQL has no TRIM before 2017; LTRIM(RTRIM()) works everywhere
        funcs = [f if f["name"] != "TRIM" else {**f, "insert": "LTRIM(RTRIM(…))"} for f in funcs]
    return {"database": connectors.DIALECT_NAME.get(conn.db_type, conn.db_type),
            "tables": [{"name": connectors.table_fqn(t), "columns": [{"name": c["name"], "type": c.get("type") or ""} for c in t["columns"]]}
                       for t in (conn.schema_json or {}).get("tables", [])],
            "functions": funcs, "operators": ["+", "-", "*", "/", "(", ")", "=", "<>", ">", "<", "AND", "OR", "NOT", "IN (…)", "IS NULL", "'text'"]}


def check_expression(conn, expression: str) -> dict:
    """Whether the expression is one valid SQL expression for this database, the table.field references it uses and whether they
    exist. Text, not data: nothing is run here."""
    import sqlglot
    from sqlglot import exp
    from . import connectors, graph
    if is_graph(conn):
        return check_cypher(conn, expression)
    text = (expression or "").strip().rstrip(";")
    if not text:
        return {"ok": False, "problems": ["Write an expression first."], "warnings": [], "fields": [], "tables": []}
    if "…" in text:
        return {"ok": False, "problems": ["Replace each … with a field or a value."], "warnings": [], "fields": [], "tables": []}
    dialect = connectors.SQLGLOT_DIALECT.get(conn.db_type, "duckdb")
    try:
        tree = sqlglot.parse_one(f"SELECT {text} AS value", read=dialect)
    except sqlglot.errors.ParseError as e:
        msg = str(e).split("\n")[0]
        return {"ok": False, "problems": [f"This is not a valid {connectors.DIALECT_NAME.get(conn.db_type, '')} expression: {msg}"], "warnings": [], "fields": [], "tables": []}
    sel = tree.expressions if isinstance(tree, exp.Select) else []
    problems = []
    if not isinstance(tree, exp.Select) or len(sel) != 1 or tree.args.get("from") or tree.args.get("from_") or tree.find(exp.Subquery, exp.Union):
        problems.append("Write one expression, such as SUM(invoice_lines.net_amount), not a whole query.")
    tables, fields, bare = graph.tables_of(conn), [], []
    for col in tree.find_all(exp.Column):
        t = col.table
        if not t:
            bare.append(col.name)
            continue
        found = tables.get(t.lower())
        name = found and graph._col(found, col.name)
        if not name:
            problems.append(f"{t}.{col.name} is not a field of this data model." if found else f"There is no table {t} in this data model.")
        else:
            f = f"{connectors.table_fqn(found)}.{name}"
            if f not in fields:
                fields.append(f)
    if bare:
        problems.append("Write each field with its table, e.g. invoices.net_amount (not " + ", ".join(sorted(set(bare))) + ") - "
                        "the same field name may exist in several tables.")
    warnings = [] if tree.find(exp.AggFunc) else ["There is no total (SUM, COUNT, AVG…): a measure is usually a total over many rows."]
    tbls = sorted({f.rsplit(".", 1)[0] for f in fields})
    return {"ok": not problems, "problems": problems, "warnings": warnings, "fields": fields, "tables": tbls,
            "sql": sel[0].this.sql(dialect=dialect) if len(sel) == 1 else text}


_CYPHER_AGG = {"sum", "count", "avg", "min", "max", "collect", "percentiledisc", "percentilecont", "stdev", "stdevp"}
_CYPHER_CLAUSES = {"match", "optional", "return", "with", "unwind", "where", "union", "order", "limit", "skip", "call", "yield"}
_CYPHER_NAMESPACES = {"date", "datetime", "localdatetime", "time", "localtime", "duration", "point", "vector"}


def check_cypher(conn, expression: str) -> dict:
    """The Cypher counterpart of check_expression: one aggregate expression over `Label.property` references (a node label or a
    relationship type, a dot, a property - the same shape as table.field), checked against the synced graph model and the read-only
    Cypher guard. Text only: nothing is run here."""
    from . import cypherguard
    text = (expression or "").strip().rstrip(";")
    empty = {"ok": False, "warnings": [], "fields": [], "tables": []}
    if not text:
        return {**empty, "problems": ["Write an expression first."]}
    if "…" in text:
        return {**empty, "problems": ["Replace each … with a property or a value."]}
    try:
        toks = cypherguard._tokens(text)
        cypherguard.check("RETURN " + text + " AS value")
    except cypherguard.CypherBlocked as e:
        return {**empty, "problems": [str(e)]}
    problems = []
    if any(k == "word" and v.lower() in _CYPHER_CLAUSES and not (i and toks[i - 1] == ("punct", ".")) for i, (k, v) in enumerate(toks)):
        problems.append("Write one expression, such as sum(Transaction.amount), not a whole query (no MATCH, WHERE or RETURN).")
    model = {t["name"].lower(): t for t in (conn.schema_json or {}).get("tables", [])}
    fields, used, aggregated = [], [], False
    for i, (k, v) in enumerate(toks):
        if k not in ("word", "name"):
            continue
        prev = toks[i - 1] if i else ("", "")
        nxt = toks[i + 1] if i + 1 < len(toks) else ("", "")
        if prev == ("punct", "."):
            continue
        if k == "word" and nxt == ("punct", "(") and v.lower() in _CYPHER_AGG:
            aggregated = True
        t = model.get(v.lower())
        if nxt == ("punct", ".") and i + 2 < len(toks) and toks[i + 2][0] in ("word", "name"):
            prop, after = toks[i + 2][1], toks[i + 3] if i + 3 < len(toks) else ("", "")
            if v.lower() in _CYPHER_NAMESPACES and (after == ("punct", "(") or t is None):
                continue                                                   # date.truncate(...), duration.inDays(...)
            if t is None:
                problems.append(f"There is no node label or relationship type {v} in this graph." if v.lower() not in {"n", "a", "b", "r", "t", "c", "m"}
                                else f"Write each property with its label, e.g. Transaction.amount (not {v}.{prop}) - there is no pattern variable here.")
                continue
            name = next((c["name"] for c in t["columns"] if c["name"].lower() == prop.lower()), None)
            if not name:
                problems.append(f"{t['name']}.{prop} is not a property of {t['name']} in this graph.")
                continue
            f = f"{t['name']}.{name}"
            if f not in fields:
                fields.append(f)
            if t["name"] not in used:
                used.append(t["name"])
        elif t is not None and not (prev[0] == "punct" and prev[1] in "{") and nxt != ("punct", ":"):
            if t["name"] not in used:                                      # count(Transaction): the nodes of that label
                used.append(t["name"])
    warnings = [] if aggregated else ["There is no total (sum, count, avg…): a measure is usually a total over many nodes or relationships."]
    return {"ok": not problems, "problems": problems, "warnings": warnings, "fields": fields, "tables": sorted(used), "sql": text}


def _cypher_trial(conn, checked: dict) -> str | None:
    """`MATCH <the pattern> RETURN <the expression> AS value`: one label, one relationship type, or two labels with a relationship
    type between them (either direction). Anything else cannot be tried without guessing a pattern."""
    import re
    names = checked["tables"]
    model = {t["name"]: t for t in (conn.schema_json or {}).get("tables", [])}
    q = lambda n: "`" + n.replace("`", "``") + "`"
    kinds = [(model.get(n) or {}).get("type") for n in names]

    def substitute(mapping: dict) -> str:
        out = checked["sql"]
        for label, var in mapping.items():
            out = re.sub(rf"(?<![\w.`]){re.escape(label)}(?![\w`])", var, out, flags=re.I)
        return out
    if len(names) == 1 and kinds == ["node"]:
        return f"MATCH (a:{q(names[0])}) RETURN {substitute({names[0]: 'a'})} AS value"
    if len(names) == 1 and kinds == ["relationship"]:
        return f"MATCH ()-[a:{q(names[0])}]->() RETURN {substitute({names[0]: 'a'})} AS value"
    if len(names) == 2 and kinds == ["node", "node"]:
        raw = (conn.schema_json or {}).get("graph") or {}
        for r in raw.get("relationship_types", []):
            for j in r.get("joins", []):
                for x, y in ((names[0], names[1]), (names[1], names[0])):
                    if (j["from"], j["to"]) == (x, y):
                        return f"MATCH (a:{q(x)})-[:{q(r['type'])}]->(b:{q(y)}) RETURN {substitute({x: 'a', y: 'b'})} AS value"
    return None


def trial_sql(db, conn, checked: dict) -> str | None:
    """A query that computes the expression over its table - or two tables joined by a confirmed join - or None when its tables
    cannot be joined that simply. The query is run like any other (guard, the person's data filters, masking)."""
    from sqlalchemy import select as sa_select
    from .models import GraphEdge
    if is_graph(conn):
        return _cypher_trial(conn, checked)
    t = checked["tables"]
    if len(t) == 1:
        return f"SELECT {checked['sql']} AS value FROM {t[0]}"
    if len(t) != 2:
        return None
    for e in db.scalars(sa_select(GraphEdge).where(GraphEdge.left_connection_id == conn.id, GraphEdge.right_connection_id == conn.id,
                                                   GraphEdge.status == "confirmed")):
        if {e.left_table.lower(), e.right_table.lower()} == {x.lower() for x in t}:
            on = " AND ".join(f"{e.left_table}.{a} = {e.right_table}.{b}" for a, b in zip(e.left_columns, e.right_columns))
            return f"SELECT {checked['sql']} AS value FROM {e.left_table} JOIN {e.right_table} ON {on}"
    return None


# ---- suggested measures: the AI proposes KPI definitions for an industry from the data model's names and training text ----------
SUGGEST_PROMPT_VERSION = "measures-suggest-1"
INDUSTRIES = ["FMCG / consumer goods distribution", "Retail", "Manufacturing", "Wholesale and trading", "Banking and lending",
              "Insurance", "Software / SaaS", "Healthcare", "Logistics", "Professional services"]
SUGGEST_SYSTEM = """You are a finance and business-intelligence analyst. You propose the business measures (KPI definitions) that a
company in the industry {industry} would track, using ONLY the tables and fields of the data model below. You never see data.

Return JSON only: {{"measures": [{{"key": "snake_case_key", "name": "Short name", "formula": "the definition in business words",
"sql_expression": "one {dialect} SQL expression over table.field references, e.g. SUM(invoice_lines.net_amount)",
"aggregation": one of {aggregations}, "unit": one of {units}, "grain": "...", "date_basis": "...", "exclusions": "...",
"source_fields": ["table.field", ...], "open_decisions": ["a business question someone must decide", ...]}}]}}

Rules: up to {limit} measures, the most important for this industry first; every field written as table.field and present in the
schema; a ratio or percentage is a ratio of totals (100.0 * SUM(a) / NULLIF(SUM(b), 0)), never an average of row ratios, with
aggregation "ratio"; a balance at a date (outstanding, stock on hand) is "semi_additive"; follow the field dictionary and business
notes (cancelled documents, returns, taxes); do not repeat the existing measures listed; list as open decisions anything the
documentation does not settle. Measures the schema cannot support are left out."""


SUGGEST_SYSTEM_CYPHER = """You are a finance and business-intelligence analyst. You propose the business measures (KPI definitions) that a
company in the industry {industry} would track, using ONLY the node labels, relationship types and properties of the graph below.
You never see data.

Return JSON only: {{"measures": [{{"key": "snake_case_key", "name": "Short name", "formula": "the definition in business words",
"sql_expression": "one Cypher aggregate expression over Label.property references, e.g. sum(Transaction.amount)",
"aggregation": one of {aggregations}, "unit": one of {units}, "grain": "...", "date_basis": "...", "exclusions": "...",
"source_fields": ["Label.property", ...], "open_decisions": ["a business question someone must decide", ...]}}]}}

Rules: up to {limit} measures, the most important for this industry first. The expression is Cypher, not SQL: only the expression
(no MATCH, WHERE or RETURN); every property is written Label.property with the label or relationship type exactly as listed, and
exists in the graph; aggregate with sum, count, avg, min, max (count(Transaction) counts the nodes of a label); a ratio or percentage
is a ratio of totals - 100.0 * sum(a) / CASE WHEN sum(b) = 0 THEN null ELSE sum(b) END (Cypher has no NULLIF) - never an average of
row ratios, with aggregation "ratio"; a condition inside a total is sum(CASE WHEN Transaction.status = 'Settled' THEN Transaction.amount
ELSE 0 END); dates use date.truncate('month', X.date), .year, duration.inDays(a, b).days; a balance at a date is "semi_additive".
Use only read-only Cypher functions; never CREATE, MERGE, SET, DELETE, apoc.* or a procedure. Follow the business notes; do not
repeat the existing measures listed; list as open decisions anything the documentation does not settle. Measures the graph cannot
support are left out."""


def _graph_schema_lines(conn) -> list[str]:
    """The graph as text for a prompt: `(:Label) property type, ...` and `[:TYPE] (:A)->(:B) property type, ...` - names and types only."""
    out = ["## Node labels and relationship types"]
    for t in (conn.schema_json or {}).get("tables", []):
        props = ", ".join(f"{c['name']} {c.get('type') or ''}".strip() for c in t["columns"]) or "(no properties)"
        if t.get("type") == "relationship":
            out.append(f"[:{t['name']}] {(t.get('comment') or '').replace('Relationship type', '').strip()} properties: {props}")
        else:
            out.append(f"(:{t['name']}) properties: {props}")
    return out


def suggest_prompt(db, conn, industry: str, limit: int = 10) -> tuple[str, str]:
    """The prompt for suggested measures: table and field names with types, the approved field dictionary and business notes, the
    existing measures' names - names and approved training text only, never data (rule 1)."""
    from sqlalchemy import select as sa_select
    from . import connectors
    from .models import TrainingItem
    if is_graph(conn):
        system = SUGGEST_SYSTEM_CYPHER.format(industry=industry, limit=limit, aggregations=", ".join(AGGREGATIONS), units=", ".join(UNITS))
        parts = _graph_schema_lines(conn)
    else:
        system = SUGGEST_SYSTEM.format(industry=industry, dialect=connectors.DIALECT_NAME.get(conn.db_type, "SQL"), limit=limit,
                                       aggregations=", ".join(AGGREGATIONS), units=", ".join(UNITS))
        parts = ["## Tables and fields"]
        for t in (conn.schema_json or {}).get("tables", []):
            parts.append(f"{connectors.table_fqn(t)}: " + ", ".join(f"{c['name']} {c.get('type') or ''}".strip() for c in t["columns"]))
    items = list(db.scalars(sa_select(TrainingItem).where(TrainingItem.connection_id == conn.id, TrainingItem.status == "approved",
                                                          TrainingItem.kind.in_(["ddl", "documentation"])).order_by(TrainingItem.id)))
    ddl = [i.content for i in items if i.kind == "ddl"]
    if ddl:
        parts += ["", "## Field dictionary", "\n".join(ddl)[:12000]]
    docs = [f"### {i.title}\n{i.content}" for i in items if i.kind == "documentation"]
    if docs:
        parts += ["", "## Business notes", "\n\n".join(docs)[:12000]]
    have = db.scalars(sa_select(BusinessMeasure).where(BusinessMeasure.connection_id == conn.id, BusinessMeasure.status != "retired")).all()
    if have:
        parts += ["", "## Existing measures (do not repeat)", "\n".join(f"{m.key}: {m.name}" for m in have)]
    parts += ["", f"Propose the measures for: {industry}"]
    return system, "\n".join(parts)


def suggest(db, conn, model, industry: str, limit: int = 10) -> dict:
    """Ask the AI for measures, then check each: valid definition, a key not already used, the SQL expression against the real
    fields. Nothing is saved - the steward picks which to keep, and those are drafts that wait for approval."""
    from . import llm
    industry = (industry or "").strip()[:120] or "general business"
    system, user = suggest_prompt(db, conn, industry, limit)
    res = llm.complete(model, system, user)
    raw = (llm.parse_json(res.text) or {}).get("measures") or []
    taken = {k for (k,) in db.query(BusinessMeasure.key).filter(BusinessMeasure.connection_id == conn.id)}
    out = []
    for m in raw[:limit * 2] if isinstance(raw, list) else []:
        if not isinstance(m, dict):
            continue
        body = {**m, "assumptions": [{"text": str(t), "status": "open"} for t in (m.get("open_decisions") or []) if str(t).strip()],
                "owner": "", "description": m.get("description") or ""}
        try:
            item = clean(body)
        except ValueError:
            continue
        if item["key"] in taken:
            continue
        taken.add(item["key"])
        checked = check_expression(conn, item["sql_expression"]) if item["sql_expression"] else None
        if checked and checked["ok"]:
            item["source_fields"] = checked["fields"]
        out.append({**item, "check": checked})
        if len(out) >= limit:
            break
    return {"industry": industry, "measures": out, "model": model.name, "prompt_version": SUGGEST_PROMPT_VERSION,
            "input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
            "cost": (res.input_tokens * (model.price_in or 0) + res.output_tokens * (model.price_out or 0)) / 1_000_000}
