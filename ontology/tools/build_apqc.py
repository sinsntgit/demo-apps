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
        "domain": f"Business process taxonomy for {who}: the {counts[1]} categories, {counts[2]} process groups and {counts[3]} processes of the APQC {label} Process Classification Framework, version 8.0, with the structure for activities, tasks, owners, systems and measures",
        "scope": f"The APQC {label} PCF down to process level (hierarchy ids and names), the structure of a process classification, the units and roles that own processes, the systems that support them and the measures used to benchmark them.",
        "summary": f"A way to describe how {who} work as a hierarchy of processes, using the APQC {label} Process Classification Framework version 8.0. Its {counts[1]} categories, {counts[2]} process groups and {counts[3]} processes are included, each with its hierarchy id (such as 4.1.2). Processes can be owned by organisation units and roles, supported by systems and judged by measures.",
        "purpose": "Gives enterprise architecture, process excellence and benchmarking teams one shared structure for mapping processes, systems, owners and KPIs, and for finding gaps and overlaps.",
        "read": (f"A Process category holds Process groups; a Process group holds Processes; a Process breaks into Activities and Tasks. Every element has a PCF id, a name and a level. "
                 f"The categories, process groups and processes of the {label} framework are included as values, labelled with their hierarchy id. The {counts.get(4, 0)} activities and {counts.get(5, 0)} tasks below them, the element descriptions and the metrics are not included: take them from APQC's workbook at www.apqc.org/pcf. "
                 f"APQC NOTICE: {notice} This work is based in part on an Industry Process Classification Framework (PCF), an open standard developed by APQC and IBM to promote benchmarking and best practices worldwide. To download the full PCF or other industry-specific versions, please visit www.apqc.org/pcf."),
        "stdhow": f"The categories, process groups and processes are the names and hierarchy ids of the APQC {label} PCF version 8.0 workbook; the structure around them is this application's. Lower levels, descriptions and measures come from APQC.",
        "cats": vals[1], "groups": vals[2], "procs": vals[3],
    }
    for k, v in fields.items():
        t = t.replace("{" + k + "}", v.replace("\n", " "))
    out = ROOT / "library" / f"apqc-pcf-{key}.onto"
    out.write_text(t, encoding="utf-8")
    print(out.name, counts)


if __name__ == "__main__":
    for a in sys.argv[1:]:
        k, p = a.split("=", 1)
        build(k, p)
