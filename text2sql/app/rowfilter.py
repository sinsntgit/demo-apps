"""Row-level data filters.

An administrator attaches a condition to a table ("region = 'North'") for everyone, a role
or named users. Before a query runs, every reference to that table is replaced by a
filtered sub-select, so the restriction holds however the SQL was written - by the model,
edited by the user, or stored in a report. Administrators are not filtered.
"""
import re

import sqlglot
from sqlalchemy import or_, select
from sqlglot import exp

from .models import DataFilter, UserGroupMember
from .sqlguard import _FORBIDDEN_FUNCS, SQLGLOT_DIALECT, Checked, SQLBlocked, _func_names

PLACEHOLDERS = ("{user_email}", "{user_name}", "{user_id}")


def applicable(db, user, conn, linked: bool = True) -> list:
    """The filters that apply to this person on this data model; with `linked`, also the ones they imply for tables that
    point to a filtered table through a confirmed join (see linked_filters)."""
    direct = direct_filters(db, user, conn)
    return direct + (linked_filters(db, conn, direct, user) if linked and direct else [])


def direct_filters(db, user, conn) -> list[DataFilter]:
    if user.role == "admin":
        return []
    groups = list(db.scalars(select(UserGroupMember.group_id).where(UserGroupMember.user_id == user.id)))
    who = [DataFilter.scope == "all",
           (DataFilter.scope == "role") & (DataFilter.role == user.role),
           (DataFilter.scope == "user") & (DataFilter.user_id == user.id)]
    if groups:
        who.append((DataFilter.scope == "group") & DataFilter.group_id.in_(groups))
    return list(db.scalars(select(DataFilter).where(
        DataFilter.connection_id == conn.id, DataFilter.enabled, or_(*who))))


MAX_HOPS = 4


def _named_key(t: dict | None, col: str) -> bool:
    """`col` identifies a row of table t: its primary key, or a key-like column named after the table (customer_id in
    customers, invoice_no in invoices, credit_note_no in credit_notes)."""
    from . import graph
    if t is None:
        return False
    pk = {c["name"].lower() for c in t["columns"] if c.get("pk")}
    if pk:
        return pk == {col.lower()}
    bare = re.sub(r"^(dim|fact|fct|d|f|tbl|tb|t|ref|lkp|lu|mst|master|stg)_+", "", t["name"].lower())   # dim_geography -> geography
    stems = set()
    for n in {graph.norm(t["name"]), graph.norm(bare)}:
        stems |= {n, n[:-1] if n.endswith("s") else n, n[:-3] + "y" if n.endswith("ies") else n}
    w = graph.words(col)
    return graph.keylike(col, t["name"]) and len(w) > 1 and graph.norm("".join(w[:-1])) in stems


def _first(t: dict | None, col: str) -> bool:
    return bool(t and t["columns"] and t["columns"][0]["name"].lower() == col.lower())


def linked_filters(db, conn, direct: list, user) -> list:
    """Filters that follow joins. A filter on customers ("region = 'North'") also narrows every table that refers
    to a customer through a confirmed or suggested (never a rejected) single-column join - invoices by customer_id, then invoice lines by invoice_no, and
    so on up to MAX_HOPS - to the rows of the customers that pass. Only the referring side is narrowed: a lookup table
    such as products is never filtered because orders refer to it. Each derived filter carries the id of the filter it
    comes from."""
    from types import SimpleNamespace

    from . import connectors, graph
    from .models import GraphEdge
    tables = graph.tables_of(conn)
    dialect = SQLGLOT_DIALECT.get(conn.db_type)
    # confirmed and suggested joins (narrowing on a suggestion can only show less, never more); a rejected one is never followed
    edges = list(db.scalars(select(GraphEdge).where(GraphEdge.left_connection_id == conn.id, GraphEdge.right_connection_id == conn.id)))
    rejected = {frozenset({(e.left_table.lower(), tuple(c.lower() for c in e.left_columns or [])),
                           (e.right_table.lower(), tuple(c.lower() for c in e.right_columns or []))}) for e in edges if e.status == "rejected"}
    pairs = []                                            # (parent table, parent column, child table, child column)
    for e in edges:
        if e.status == "rejected":
            continue
        if len(e.left_columns or []) != 1 or len(e.right_columns or []) != 1:
            continue
        lt, lc, rt, rc = e.left_table, e.left_columns[0], e.right_table, e.right_columns[0]
        if e.cardinality in ("1:N", "N:1", "1:1"):
            lkey, rkey = e.cardinality in ("1:N", "1:1"), e.cardinality in ("N:1", "1:1")
        else:                                             # not stated: a key named after its table, else the table's first column
            tl, tr = tables.get(lt.lower()), tables.get(rt.lower())
            lkey, rkey = _named_key(tl, lc), _named_key(tr, rc)
            if lkey == rkey:
                lkey, rkey = _first(tl, lc), _first(tr, rc)
        if rkey and not lkey:
            pairs.append((rt, rc, lt, lc))
        elif lkey and not rkey:
            pairs.append((lt, lc, rt, rc))
    # and by the schema itself: a column named like another table's own key refers to it (write_offs.invoice_no -> invoices)
    seen = {(p[0].lower(), p[2].lower()) for p in pairs}
    for pt in tables.values():
        for pcol in pt["columns"]:
            if not _named_key(pt, pcol["name"]):
                continue
            for ct in tables.values():
                if ct is pt:
                    continue
                ccol = next((c["name"] for c in ct["columns"] if graph.norm(c["name"]) == graph.norm(pcol["name"])), None)
                pair = frozenset({(connectors.table_fqn(pt).lower(), (pcol["name"].lower(),)), (connectors.table_fqn(ct).lower(), ((ccol or "").lower(),))})
                if ccol and not _named_key(ct, ccol) and pair not in rejected and (connectors.table_fqn(pt).lower(), connectors.table_fqn(ct).lower()) not in seen:
                    pairs.append((connectors.table_fqn(pt), pcol["name"], connectors.table_fqn(ct), ccol))
    # the condition each table's rows must meet, as a parsed tree; start with the administrator's filters
    conds: dict[str, tuple[list, int]] = {}
    for f in direct:
        try:
            c = f.tree.copy() if getattr(f, "tree", None) is not None else _parse(_fill(f.condition, user), conn.db_type)
        except ValueError:
            continue                                      # an invalid filter is refused where it is applied
        key = f.table_name.split(".")[-1].strip('"`[]').lower()
        conds.setdefault(key, ([], f.id))[0].append(c)
    direct_tables = set(conds)
    names, frontier = {}, list(conds)
    for _ in range(MAX_HOPS):
        nxt = []
        for parent in frontier:
            pconds, fid = conds[parent]
            for pt, pc, ct, cc in pairs:
                child = ct.split(".")[-1].lower()
                if pt.split(".")[-1].lower() != parent or child in direct_tables or child == parent:
                    continue
                inner = exp.select(exp.column(pc)).from_(exp.to_table(pt, dialect=dialect)).where(*[c.copy() for c in pconds])
                tree = exp.column(cc).isin(query=inner)
                if child in conds:                       # reached from another parent too: it must meet both
                    if any(t.sql() == tree.sql() for t in conds[child][0]):
                        continue
                    conds[child][0].append(tree)
                else:
                    conds[child] = ([tree], fid)
                    names[child] = (ct, pt)
                    nxt.append(child)
        frontier = nxt
        if not frontier:
            break
    return [SimpleNamespace(id=conds[k][1], table_name=names[k][0], condition="", tree=t, linked_from=names[k][1])
            for k in names for t in conds[k][0]]


def _lit(value) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def _fill(condition: str, user) -> str:
    """Substitute the signed-in user's attributes as safely quoted literals."""
    out = condition.replace("{user_email}", _lit(user.email)).replace("{user_name}", _lit(user.name))
    return out.replace("{user_id}", str(int(user.id)))


def _parse(condition: str, db_type: str):
    try:
        tree = sqlglot.parse_one(f"SELECT 1 FROM t WHERE {condition}", read=SQLGLOT_DIALECT.get(db_type))
    except Exception:
        raise ValueError("The condition is not valid SQL for this database.")
    where = tree.args.get("where")
    if where is None or not isinstance(tree, exp.Select):
        raise ValueError("Enter a single condition, for example: region = 'North'")
    extra = [k for k in ("group", "having", "order", "limit", "joins") if tree.args.get(k)]
    if extra or ";" in re.sub(r"'(?:[^']|'')*'", "", condition):
        raise ValueError("Enter only a condition (what would follow WHERE), nothing else.")
    cond = where.this
    if cond.find(exp.Select) or cond.find(exp.Subquery):
        raise ValueError("Sub-queries are not allowed in a data filter.")
    for name in _func_names(cond):
        if name in _FORBIDDEN_FUNCS:
            raise ValueError(f"Function not allowed: {name}().")
    return cond


def validate(condition: str, db_type: str):
    """Raises ValueError with a user-facing message if the condition cannot be used."""
    if not condition.strip():
        raise ValueError("A condition is required.")
    probe = condition
    for p in PLACEHOLDERS:
        probe = probe.replace(p, "1" if p == "{user_id}" else "'x'")
    if re.search(r"\{[^}]*\}", re.sub(r"'(?:[^']|'')*'", "", probe)):
        raise ValueError("Unknown placeholder. Available: " + ", ".join(PLACEHOLDERS))
    _parse(probe, db_type)


def _matches(table: exp.Table, name: str) -> bool:
    parts = [p.strip().strip('"`[]').lower() for p in name.split(".") if p.strip()]
    if not parts or table.name.lower() != parts[-1]:
        return False
    return len(parts) == 1 or not table.db or table.db.lower() == parts[-2]


def apply(checked: Checked, filters: list[DataFilter], db_type: str, user) -> tuple[str, list[int]]:
    """Returns (sql_to_run, ids of the filters that took effect)."""
    if not filters:
        return checked.sql, []
    if checked.tree is None:
        raise SQLBlocked("This SQL uses syntax that cannot be checked against your data filters. "
                         "Rephrase the question or simplify the query.")
    tree = checked.tree.copy()
    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used: list[int] = []
    for table in list(tree.find_all(exp.Table)):
        hits = [f for f in filters if table.name and _matches(table, f.table_name)]
        if not hits:
            continue
        if table.name.lower() in cte_names and not table.db:
            raise SQLBlocked(f"A sub-query is named '{table.name}', the same as a table with a data filter. "
                             "Give it a different name.")
        if table.args.get("pivots") or table.args.get("sample"):
            raise SQLBlocked(f"PIVOT / SAMPLE directly on '{table.name}' cannot be combined with your data filters. "
                             "Select from the table in a sub-query first.")
        try:
            conds = [f.tree.copy() if getattr(f, "tree", None) is not None else _parse(_fill(f.condition, user), db_type) for f in hits]
        except ValueError as e:
            raise SQLBlocked(f"A data filter on '{table.name}' is invalid ({e}). Ask an administrator to fix it.")
        inner = exp.Table(this=table.this.copy(), db=table.args.get("db"), catalog=table.args.get("catalog"))
        table.replace(exp.select("*").from_(inner).where(*conds).subquery(table.alias or table.name))
        used += [f.id for f in hits]
    return tree.sql(dialect=SQLGLOT_DIALECT.get(db_type)), sorted(set(used))
