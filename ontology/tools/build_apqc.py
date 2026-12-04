"""Builds the APQC library entries from APQC's own PCF Excel workbooks (version 8.0, "Combined" sheet).

    python tools/build_apqc.py consumer-products=<file.xlsx> banking=<file.xlsx> ...

Needs openpyxl (not a runtime dependency). Writes library/apqc-pcf-<key>.onto with the categories, process groups
and processes (levels 1-3) as controlled values, plus APQC's copyright notice and attribution, which the licence
requires in every copy and derivative work. Activities and tasks (levels 4-5) stay in APQC's workbook.
"""
import re
import sys
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
META = {
    "consumer-products": ("Consumer Products", "Consumer goods & retail", "consumer products companies"),
    "consumer-electronics": ("Consumer Electronics", "Consumer goods & retail", "consumer electronics companies"),
    "banking": ("Banking", "Banking & financial services", "banks"),
    "utilities": ("Utilities", "Energy & utilities", "utilities"),
}


def level(h):
    h = str(h)
    return 1 if h.endswith(".0") and h.count(".") == 1 else h.count(".") + 1


def clean(s):
    return re.sub(r"\s+", " ", str(s).replace("/", " or ").replace(",", "").replace("|", " ")).strip()


def sqlite(key, label, rows, notice):
    """The framework as a SQLite database with declared foreign keys, ready to load as a data source."""
    import sqlite3
    tables = {1: "process_category", 2: "process_group", 3: "process", 4: "activity", 5: "task"}
    out = ROOT / "samples" / "apqc" / f"apqc-pcf-{key}.sqlite"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    db = sqlite3.connect(out)
    for lv, t in tables.items():
        parent = tables.get(lv - 1)
        db.execute(f"CREATE TABLE {t} (pcf_id INTEGER PRIMARY KEY, hierarchy_id TEXT NOT NULL, name TEXT NOT NULL, level INTEGER NOT NULL, description TEXT, "
                   f"metrics_available TEXT" + (f", {parent}_id INTEGER NOT NULL REFERENCES {parent}(pcf_id)" if parent else "") + ")")
    db.execute("CREATE TABLE notice (text TEXT)")
    db.execute("INSERT INTO notice VALUES (?)", (f"APQC {label} Process Classification Framework version 8.0. " + notice,))
    last = {}
    for r in rows:
        lv = level(r[1])
        last[lv] = int(r[0])
        parent = tables.get(lv - 1)
        cols = "pcf_id, hierarchy_id, name, level, description, metrics_available" + (f", {parent}_id" if parent else "")
        vals = [int(r[0]), str(r[1]), str(r[2]).strip(), lv, (str(r[6]).strip() if len(r) > 6 and r[6] else None), (str(r[5]) if r[5] else None)] + ([last[lv - 1]] if parent else [])
        db.execute(f"INSERT INTO {tables[lv]} ({cols}) VALUES ({','.join('?' * len(vals))})", vals)
    db.commit()
    db.close()


def build(key, path):
    label, industry, who = META[key]
    wb = openpyxl.load_workbook(path, read_only=True)
    notice = " ".join(str(r[0]) for r in wb["Copyright and Attribution"].iter_rows(values_only=True)
                      if r[0] and ("COPYRIGHT" not in str(r[0]) or len(str(r[0])) > 40) and "reserve all rights" in str(r[0]))
    rows = [r for r in wb["Combined"].iter_rows(min_row=2, values_only=True) if r[0]]
    by = {1: [], 2: [], 3: []}
    counts = {}
    for r in rows:
        lv = level(r[1])
        counts[lv] = counts.get(lv, 0) + 1
        if lv <= 3:
            by[lv].append(f"{r[1]} {clean(r[2])}")
    vals = {k: "* " + ", ".join(v) for k, v in by.items()}
    t = (ROOT / "tools" / "apqc_base.onto.tpl").read_text(encoding="utf-8")
    fields = {
        "id": f"apqc-pcf-{key}", "name": f"APQC PCF - {label} (8.0)", "industry": industry,
        "domain": f"Business process taxonomy for {who}: the structure of the APQC {label} Process Classification Framework, version 8.0 ({counts[1]} categories, {counts[2]} process groups, {counts[3]} processes), its levels linked to each other (category, process group, process, activity, task), and the structure for owners, systems and measures",
        "scope": f"The levels of the APQC {label} PCF and how each links to the one above, the structure of a process classification, the units and roles that own processes, the systems that support them and the measures used to benchmark them.",
        "summary": f"A way to describe how {who} work as a hierarchy of processes, using the APQC {label} Process Classification Framework version 8.0. Each process group is linked to its category, each process to its group, each activity to its process and each task to its activity, so the whole framework can be loaded as a knowledge graph from APQC's data. Processes can be owned by organisation units and roles, supported by systems and judged by measures.",
        "purpose": "Gives enterprise architecture, process excellence and benchmarking teams one shared structure for mapping processes, systems, owners and KPIs, and for finding gaps and overlaps.",
        "read": (f"A Process category holds Process groups; a Process group holds Processes; a Process breaks into Activities and Tasks. Every element has a PCF id, a name and a level. "
                 f"The {label} framework itself ({counts[1]} categories, {counts[2]} process groups, {counts[3]} processes, {counts.get(4, 0)} activities and {counts.get(5, 0)} tasks) is data, not part of the ontology: load the ready-made SQLite file samples/apqc/apqc-pcf-{key}.sqlite as a data source to see every element linked to its group, process and category in a knowledge graph. The metrics are not included. "
                 f"APQC NOTICE: {notice} This work is based in part on an Industry Process Classification Framework (PCF), an open standard developed by APQC and IBM to promote benchmarking and best practices worldwide. To download the full PCF or other industry-specific versions, please visit www.apqc.org/pcf."),
        "stdhow": f"The levels, hierarchy ids and names are those of the APQC {label} PCF version 8.0 workbook; the classes, links and the structure around them are this application's.",
            }
    for k, v in fields.items():
        t = t.replace("{" + k + "}", v.replace("\n", " "))
    sqlite(key, label, rows, notice)
    out = ROOT / "library" / f"apqc-pcf-{key}.onto"
    out.write_text(t, encoding="utf-8")
    print(out.name, counts)


if __name__ == "__main__":
    for a in sys.argv[1:]:
        k, p = a.split("=", 1)
        build(k, p)
