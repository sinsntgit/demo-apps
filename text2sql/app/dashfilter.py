"""Dashboard filters (Year, Region, Country ... at the top of a dashboard).

A filter is linked once per data model to a table and column ("Country = customers.country in FMCG"). When a viewer picks
values, each answer of that data model is re-run with an extra condition on that table - through the same rewrite as the
administrator's data filters (rowfilter.apply): every reference to the table becomes a filtered sub-select, and the
condition also follows joins to the tables that refer to it (rowfilter.linked_filters). So a filter can only ever narrow
what the viewer may already see; their own data filters and masking still apply underneath. The values chosen are put in
the SQL only as literals built by sqlglot - never as text. An answer whose data model has no link for a chosen filter is
shown unfiltered and says so ("not filtered by Country")."""
from datetime import date, timedelta
from types import SimpleNamespace

from sqlglot import exp

from . import rowfilter, sqlguard

_BASE_ID = -1000          # dashboard filters get negative ids, so they never mix with the administrator's data filters


def _literal(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return exp.Literal.number(v)
    return exp.Literal.string(str(v))


def _date(s: str) -> exp.Expression:
    return exp.cast(exp.Literal.string(s), exp.DataType.build("date"))


def condition(link: dict, flt: dict, chosen: dict) -> exp.Expression:
    """The condition on the linked column for what was chosen (cleaned by bi.clean_selection)."""
    col = exp.column(link["column"], quoted=not link["column"].isidentifier() or link["column"] != link["column"].lower())
    if flt["kind"] == "date_range":
        parts = []
        if chosen.get("from"):
            parts.append(exp.GTE(this=col.copy(), expression=_date(chosen["from"])))
        if chosen.get("to"):
            nxt = (date.fromisoformat(chosen["to"]) + timedelta(days=1)).isoformat()
            parts.append(exp.LT(this=col.copy(), expression=_date(nxt)))
        return exp.and_(*parts)
    if flt["kind"] == "year":
        ranges = [exp.and_(exp.GTE(this=col.copy(), expression=_date(f"{y}-01-01")),
                           exp.LT(this=col.copy(), expression=_date(f"{y + 1}-01-01"))) for y in chosen["years"]]
        return exp.or_(*ranges) if len(ranges) > 1 else ranges[0]
    return col.isin(*[_literal(v) for v in chosen["values"]])


def for_source(db, conn, filters: list[dict], selection: dict, user) -> tuple[list, dict]:
    """(extra filters for rowfilter.apply on this data model, {filter_id: table it is applied to}) for what the viewer chose.
    Includes the filters that follow joins from the linked table. Filters chosen but not linked to this data model are
    left out (the caller reports them as "not filtered by")."""
    direct, where = [], {}
    for i, f in enumerate(filters):
        chosen = selection.get(f["filter_id"])
        links = [ln for ln in f.get("links", []) if ln["source_id"] == conn.id]
        if not chosen or not links:
            continue
        for link in links:                               # every linked table of this data model is narrowed
            direct.append(SimpleNamespace(id=_BASE_ID - i, table_name=link["table"], condition="", tree=condition(link, f, chosen)))
        where[f["filter_id"]] = [ln["table"] for ln in links]
    if not direct:
        return [], where
    return direct + rowfilter.linked_filters(db, conn, direct, user), where


def ids_to_filters(applied: list[int], filters: list[dict]) -> list[str]:
    """The filter ids behind the negative ids rowfilter.apply reports as applied."""
    return [filters[_BASE_ID - i]["filter_id"] for i in sorted({i for i in applied if i <= _BASE_ID}) if 0 <= _BASE_ID - i < len(filters)]


def values_sql(link: dict, kind: str, db_type: str) -> str:
    """The distinct values (or years) of a linked column, for the filter's list. Run through the guard and the viewer's
    own data filters like any query."""
    if db_type == "neo4j":                         # a label and one of its properties, both spelled from the schema; guarded like any Cypher
        q_ = lambda n: "`" + str(n).replace("`", "``") + "`"
        prop = f"n.{q_(link['column'])}"
        value = f"toInteger(left(toString({prop}), 4))" if kind == "year" else prop
        return f"MATCH (n:{q_(link['table'])}) WHERE {prop} IS NOT NULL RETURN DISTINCT {value} AS value ORDER BY value LIMIT 501"
    col = exp.column(link["column"], quoted=not link["column"].isidentifier() or link["column"] != link["column"].lower())
    value = exp.Extract(this=exp.var("YEAR"), expression=col.copy()) if kind == "year" else col.copy()
    q = (exp.select(exp.alias_(value, "value")).distinct().from_(exp.to_table(link["table"], dialect=sqlguard.SQLGLOT_DIALECT.get(db_type)))
         .where(exp.not_(exp.Is(this=col.copy(), expression=exp.null()))).order_by(exp.column("value")).limit(501))
    return q.sql(dialect=sqlguard.SQLGLOT_DIALECT.get(db_type))


def neo4j_apply(res: dict, links: list[dict], flt: dict, chosen: dict) -> bool:
    """Narrow a graph answer in memory (Cypher cannot be rewritten like SQL) to the chosen nodes and their direct connections: the
    nodes of the linked label whose property is among the chosen values are kept, with the nodes they are directly connected to
    and the relationships that touch them; everything else is dropped, and so are table rows that carry a dropped node. An answer
    with no node of the linked label is left as it is. Only "values" filters; returns whether it was applied. Narrowing only."""
    import json
    if flt.get("kind") != "values" or not chosen.get("values") or not links:
        return False
    want = {str(v) for v in chosen["values"]}
    wanted = {(ln["table"], ln["column"]) for ln in links}
    g = res.get("graph")
    if not g:
        return False
    labelled = [n for n in g["nodes"] if any(lab in (n.get("labels") or []) for lab, _ in wanted)]
    if not labelled:
        return True
    picked = {n["id"] for n in labelled if any(lab in (n.get("labels") or []) and str((n.get("props") or {}).get(col)) in want for lab, col in wanted)}
    near = {r["end"] if r["start"] in picked else r["start"] for r in g["rels"] if r["start"] in picked or r["end"] in picked}
    keep = picked | near
    drop = {n["id"] for n in g["nodes"] if n["id"] not in keep}
    g["nodes"] = [n for n in g["nodes"] if n["id"] in keep]
    g["rels"] = [r for r in g["rels"] if r["start"] in picked or r["end"] in picked]
    def cell_ok(v):
        if isinstance(v, str) and v[:1] in "{[":
            try:
                d = json.loads(v)
            except ValueError:
                return True
            for n in (d.get("nodes") if isinstance(d, dict) and "nodes" in d else [d]) if isinstance(d, (dict, list)) else []:
                n = n if isinstance(n, dict) else {}
                if n.get("id") in drop:
                    return False
        return True
    res["rows"] = [r for r in res["rows"] if all(cell_ok(c) for c in r)]
    return True
