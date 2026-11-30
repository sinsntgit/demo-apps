"""Drill-through: from a figure of a grouped answer to the records behind it.

The answer's own SQL is rewritten (never written by the AI): the same FROM, joins, CTEs and WHERE, plus one condition per
grouping of the clicked row (region = 'North', DATE_TRUNC('month', d) = '2026-04-01'), selecting the columns of its sources
instead of totals, without GROUP BY / HAVING / ORDER / LIMIT, capped at MAX_ROWS. The result runs through engine.run_sql like
any stored query: the read-only guard, the viewer's data filters and masking apply."""
import sqlglot
from sqlglot import exp

from .sqlguard import SQLGLOT_DIALECT

MAX_ROWS = 500
MAX_COLUMNS = 40


class DrillError(Exception):
    pass


def _unalias(e):
    return e.this if isinstance(e, exp.Alias) else e


def _literal(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return exp.Boolean(this=v)
    if isinstance(v, (int, float)):
        return exp.Literal.number(repr(v) if isinstance(v, float) else str(v))
    if isinstance(v, str):
        if len(v) > 500 or "\x00" in v:
            raise DrillError("This value cannot be used to look up records.")
        return exp.Literal.string(v)
    raise DrillError("This value cannot be used to look up records.")


def _source_columns(src, ctes: dict, tables: dict) -> tuple[str, list[str]] | None:
    """(name to qualify with, its column names) for one FROM/JOIN source."""
    from . import graph
    if isinstance(src, exp.Table):
        alias = src.alias_or_name
        if src.name.lower() in ctes:
            cols = ctes[src.name.lower()]
        else:
            t = tables.get(src.sql().lower().replace('"', "")) or tables.get(src.name.lower())
            cols = [c["name"] for c in t["columns"]] if t else None
        return (alias, cols) if cols else None
    if isinstance(src, exp.Subquery) and isinstance(src.this, exp.Select):
        names = src.this.named_selects
        return (src.alias, names) if src.alias and names and "*" not in names else None
    return None


def _cte_columns(q) -> list[str] | None:
    """Output columns of a CTE body; a UNION takes the first branch's names; a star cannot be listed."""
    while isinstance(q, exp.Union):
        q = q.this
    if not isinstance(q, exp.Select):
        return None
    names = q.named_selects
    return None if not names or "*" in names or any(isinstance(e, exp.Star) or (isinstance(e, exp.Column) and isinstance(e.this, exp.Star))
                                                     for e in q.expressions) else names


def possible(sql: str, db_type: str) -> bool:
    """Whether an answer's figures can be traced to records: one SELECT (CTEs allowed) that adds things up."""
    try:
        tree = sqlglot.parse_one(sql, read=SQLGLOT_DIALECT.get(db_type, "duckdb"))
    except Exception:
        return False
    return isinstance(tree, exp.Select) and any(_unalias(e).find(exp.AggFunc) for e in tree.expressions)


def records_sql(sql: str, db_type: str, conn, columns: list[dict], row: list) -> str:
    """The query for the records behind one row of a grouped answer (`row` = that row's values, in the answer's columns)."""
    from . import graph
    dialect = SQLGLOT_DIALECT.get(db_type, "duckdb")
    try:
        tree = sqlglot.parse_one(sql, read=dialect)
    except Exception:
        raise DrillError("This answer's SQL cannot be read, so its records cannot be shown.")
    if not isinstance(tree, exp.Select):
        raise DrillError("Records can be shown only for an answer made of one query (not a UNION).")
    sel = tree.expressions
    if not any(_unalias(e).find(exp.AggFunc) for e in sel):
        raise DrillError("This answer already lists records - nothing is added up.")
    if len(row) != len(columns) or len(columns) != len(sel):
        raise DrillError("The row does not match this answer's columns.")
    out_names = [_unalias(e).sql() for e in sel]
    conds = []
    group = tree.args.get("group")
    for g in (group.expressions if group else []):
        idx = None
        if isinstance(g, exp.Literal) and g.is_int:                                   # GROUP BY 1
            idx = int(g.this) - 1
        elif isinstance(g, exp.Column) and not g.table:                               # GROUP BY an output alias
            idx = next((i for i, e in enumerate(sel) if isinstance(e, exp.Alias) and e.alias.lower() == g.name.lower()), None)
        if idx is None:
            idx = next((i for i, n in enumerate(out_names) if n == g.sql()), None)
        if idx is None or not 0 <= idx < len(sel):
            raise DrillError("This answer is grouped by something it does not show, so the records of one row cannot be told apart.")
        expr = _unalias(sel[idx]).copy()
        if expr.find(exp.AggFunc):
            raise DrillError("This answer's grouping cannot be traced to records.")
        lit = _literal(row[idx])
        conds.append(exp.Is(this=expr, expression=exp.Null()) if lit is None else exp.EQ(this=expr, expression=lit))
    ctes = {}
    with_ = tree.args.get("with") or tree.args.get("with_")
    for cte in (with_.expressions if with_ else []):
        cols = _cte_columns(cte.this)
        if cols:
            ctes[cte.alias.lower()] = cols
    tables = graph.tables_of(conn)
    sources = [tree.args.get("from") or tree.args.get("from_")]
    sources = [sources[0].this] if sources[0] else []
    sources += [j.this for j in tree.args.get("joins") or []]
    picked, seen = [], {}
    for src in sources:
        got = _source_columns(src, ctes, tables)
        if not got:
            raise DrillError("A part of this answer's query cannot be listed column by column, so its records cannot be shown.")
        alias, cols = got
        for c in cols:
            seen[c.lower()] = seen.get(c.lower(), 0) + 1
            picked.append((alias, c))
    if not picked:
        raise DrillError("This answer reads no table.")
    new_sel = []
    for alias, c in picked[:MAX_COLUMNS]:
        col = exp.column(c, table=alias, quoted=True)
        name = c if seen[c.lower()] == 1 else f"{alias}_{c}"
        new_sel.append(exp.alias_(col, name, quoted=True) if name != c else col)
    q = tree.copy()
    q.set("expressions", new_sel)
    for k in ("group", "having", "order", "limit", "offset", "qualify", "distinct"):
        q.set(k, None)
    for c in conds:
        q = q.where(c, copy=False)
    q = q.limit(MAX_ROWS, copy=False)
    return q.sql(dialect=dialect)
