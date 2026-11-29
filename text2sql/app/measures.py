"""Governed business measures (KPI definitions) of a data model.

A measure is edited as a working copy and takes effect only when approved: the approved copy (`BusinessMeasure.approved`) is what
the AI is told (`prompt_section`), what report figures follow (`apply_to_columns`: a ratio or a non-additive figure is never
summed; a balance is not summed over time) and what people see next to a figure (`for_columns`). Every save, approval and
retirement is kept as a version. Open business decisions ("does net sales deduct returns?") are recorded as assumptions and shown
with the measure wherever it appears: the platform never silently picks one."""
import re

from sqlalchemy import select

from .db import now
from .models import BusinessMeasure, BusinessMeasureVersion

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
    lines = ["## Business measures (approved definitions - use exactly these when the question asks for one; name result columns with the key)"]
    for m in ms:
        bits = [f"- {m['key']} ({m['name']}): {m['formula']}"]
        if m.get("sql_expression"):
            bits.append(f"  SQL: {m['sql_expression']}")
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
