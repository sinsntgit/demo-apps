"""How an answer was calculated, in words: the period, the conditions the query applied (as chips and as a list), how fresh the
data is, which data filters and definitions were used, and where the answer came from. Read from the stored SQL and the run's
own record - nothing is run and nothing is sent to the AI.

Conditions of the outermost query are the ones the person asked for ("region is North") and become chips; conditions inside
CTEs or sub-queries are part of how a figure is defined ("status is not Cancelled") and are listed as such."""
import re

import sqlglot
from sqlglot import exp

from .sqlguard import SQLGLOT_DIALECT

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}")
_OPS = {exp.EQ: "is", exp.NEQ: "is not", exp.GT: "is over", exp.GTE: "is at least", exp.LT: "is under", exp.LTE: "is at most"}
_DATE_OPS = {exp.GT: "after", exp.GTE: "from", exp.LT: "before", exp.LTE: "up to", exp.EQ: "on", exp.NEQ: "not on"}
MAX = 12


def _name(e) -> str | None:
    """A readable name for the left side: a column, or a function of one column (YEAR(invoice_date) -> invoice date year)."""
    if isinstance(e, exp.Column):
        return e.name.replace("_", " ")
    if isinstance(e, (exp.Cast, exp.Paren, exp.Lower, exp.Upper, exp.Trim)):
        return _name(e.this)
    cols = list(e.find_all(exp.Column))
    agg = {exp.Sum: "total", exp.Avg: "average", exp.Count: "number of", exp.Min: "lowest", exp.Max: "highest"}.get(type(e))
    if agg and len(cols) == 1:
        return f"{agg} {cols[0].name.replace('_', ' ')}"
    if len(cols) == 1 and isinstance(e, exp.Func):
        return f"{cols[0].name.replace('_', ' ')} ({type(e).__name__.lower()})"
    return None


def _value(e) -> str | None:
    if isinstance(e, exp.Literal):
        return e.this if e.is_string else e.this
    if isinstance(e, (exp.Cast, exp.Paren)):
        return _value(e.this)
    if isinstance(e, exp.Neg):
        v = _value(e.this)
        return None if v is None else "-" + v
    if isinstance(e, exp.Boolean):
        return "true" if e.this else "false"
    if isinstance(e, (exp.CurrentDate, exp.CurrentTimestamp)):
        return "today"
    return None


def _words(cond) -> dict | None:
    """One condition in words, or None when it is not a simple comparison of a field with values."""
    neg = isinstance(cond, exp.Not)
    c = cond.this if neg else cond
    if isinstance(c, exp.Paren):
        return _words(c.this) if not neg else None
    if isinstance(c, exp.Is):
        n = _name(c.this)
        return n and {"field": n, "text": f"{n} is {'not ' if neg else ''}blank", "date": False}
    if isinstance(c, exp.In):
        n, vals = _name(c.this), [_value(v) for v in c.expressions]
        if n and vals and None not in vals:
            shown = ", ".join(vals[:6]) + (f" and {len(vals) - 6} more" if len(vals) > 6 else "")
            return {"field": n, "text": f"{n} is {'not ' if neg else ''}{'one of ' if len(vals) > 1 else ''}{shown}", "date": False}
        return None
    if isinstance(c, exp.Between):
        n, lo, hi = _name(c.this), _value(c.args.get("low")), _value(c.args.get("high"))
        if n and lo is not None and hi is not None:
            return {"field": n, "text": f"{n} {'not ' if neg else ''}from {lo} to {hi}", "date": bool(_ISO.match(lo)), "start": lo[:10], "end": hi[:10]}
        return None
    if isinstance(c, (exp.Like, exp.ILike)):
        n, v = _name(c.this), _value(c.expression)
        if n and v is not None:
            core = v.strip("%")
            how = "contains" if v.startswith("%") and v.endswith("%") else "starts with" if v.endswith("%") else "ends with" if v.startswith("%") else "is like"
            not_how = {"contains": "does not contain", "starts with": "does not start with", "ends with": "does not end with", "is like": "is not like"}
            return {"field": n, "text": f"{n} {not_how[how] if neg else how} {core}", "date": False}
        return None
    for op, word in _OPS.items():
        if type(c) is op:
            left, right, flip = c.this, c.expression, False
            if _name(left) is None and _name(right) is not None:
                left, right, flip = right, left, True
            n, v = _name(left), _value(right)
            if n is None or v is None:
                return None
            if flip:                                   # 100 < amount -> amount is over 100
                op = {exp.GT: exp.LT, exp.LT: exp.GT, exp.GTE: exp.LTE, exp.LTE: exp.GTE}.get(op, op)
                word = _OPS[op]
            is_date = bool(_ISO.match(v)) or v == "today"
            if is_date:
                out = {"field": n, "text": f"{n} {_DATE_OPS[op]} {v[:10] if v != 'today' else v}", "date": True}
                if op in (exp.GT, exp.GTE) and v != "today":
                    out["start"] = v[:10]
                if op in (exp.LT, exp.LTE) and v != "today":
                    out["end"] = v[:10] if op is exp.LTE else _day_before(v[:10])
                if op is exp.EQ and v != "today":
                    out["start"] = out["end"] = v[:10]
                return out if not neg else {**out, "text": "not " + out["text"]}
            return {"field": n, "text": f"{n} {('not ' if neg else '')}{word} {v}", "date": False}
    return None


def _day_before(d: str) -> str:
    from datetime import date, timedelta
    try:
        return (date.fromisoformat(d) - timedelta(days=1)).isoformat()
    except ValueError:
        return d


def _conjuncts(e):
    if isinstance(e, exp.And):
        yield from _conjuncts(e.this)
        yield from _conjuncts(e.expression)
    elif isinstance(e, exp.Paren) and isinstance(e.this, exp.And):
        yield from _conjuncts(e.this)
    else:
        yield e


def conditions(sql: str, db_type: str, technical: bool = True) -> dict:
    """{"asked": [...], "definition": [...], "other": n}: the outer query's conditions (what was asked for) and those inside
    CTEs / sub-queries (part of how a figure is defined), each {"text", "field", "date", "start"?, "end"?}. A condition that is
    not a plain comparison is shown as SQL to people who see SQL, and only counted for results-only people."""
    try:
        tree = sqlglot.parse_one(sql, read=SQLGLOT_DIALECT.get(db_type, "duckdb"))
    except Exception:
        return {"asked": [], "definition": [], "other": 0}
    if not isinstance(tree, exp.Select):
        return {"asked": [], "definition": [], "other": 0}
    out, other, seen = {"asked": [], "definition": []}, 0, set()
    outer = [x for x in (tree.args.get("where"), tree.args.get("having")) if x is not None]
    inner = [w for w in tree.find_all(exp.Where, exp.Having) if all(w is not o for o in outer)]
    for kind, clauses in (("asked", outer), ("definition", inner)):
        for clause in clauses:
            for c in _conjuncts(clause.this):
                if c.find(exp.Select):
                    other += 1
                    continue
                w = _words(c)
                if w is None:
                    if technical:
                        w = {"field": "", "text": c.sql(dialect=SQLGLOT_DIALECT.get(db_type, "duckdb")), "date": False, "sql": True}
                    else:
                        other += 1
                        continue
                if (kind, w["text"]) in seen or len(out[kind]) >= MAX:
                    continue
                seen.add((kind, w["text"]))
                out[kind].append(w)
    return {**out, "other": other}


def calculation(db, run, conn, dto: dict, technical: bool = True) -> dict | None:
    """The 'How this was calculated' facts of a successful answer."""
    from . import bi
    if run.status != "success":
        return None
    plan = bool(run.plan)
    cond = conditions(run.final_sql or "", conn.db_type if conn else "files", technical) if run.final_sql and not plan \
        else {"asked": [], "definition": [], "other": 0}
    period = {"start": None, "end": None, "source": None}
    dates = [c for c in cond["asked"] + cond["definition"] if c.get("date")]
    starts, ends = [c["start"] for c in dates if c.get("start")], [c["end"] for c in dates if c.get("end")]
    if starts or ends:
        period = {"start": min(starts) if starts else None, "end": max(ends) if ends else None, "source": "query filter"}
    elif dto.get("rows") and dto.get("columns"):
        meta = bi.column_meta(dto["columns"], dto["rows"], dto.get("currency") or "")
        period = bi.reporting_period(meta, dto["columns"], dto["rows"], "", conn.db_type if conn else "files")
    if conn is None:
        fresh = None
    elif conn.db_type in ("files", "combined"):
        fresh = {"kind": "files" if conn.db_type == "files" else "combined", "at": conn.schema_synced_at.isoformat() if conn.schema_synced_at else None}
    else:
        fresh = {"kind": "live", "at": run.created_at.isoformat()}
    exclusions = [{"measure": m["name"], "text": m["exclusions"]} for m in dto.get("measures") or [] if m.get("exclusions")]
    return {"run_id": run.id, "asked_at": run.created_at.isoformat(), "model": run.model_label, "source": dto.get("answer_source"),
            "data_model": conn.name if conn else "", "illustrative": bool(conn and bi.is_sample(conn)), "freshness": fresh,
            "period": period, "asked": cond["asked"], "definition": cond["definition"], "other_conditions": cond["other"],
            "data_filters": len((run.context or {}).get("filters") or []), "rows": run.row_count, "truncated": run.truncated,
            "plan_steps": len((run.plan or {}).get("steps") or []) if plan else 0,
            "measures": [{"name": m["name"], "version": m.get("version")} for m in dto.get("measures") or []], "exclusions": exclusions}
