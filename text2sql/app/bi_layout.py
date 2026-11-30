"""The executive (grouped) report layout: a short main part ordered the way a finance reader reads, and the detail in an appendix.

Instead of one section per question (each with its KPI card, chart, donut and full table), every answer is placed by what it
is about - sales trend and mix, profitability, receivables - and shown once, with the visual that suits it: a line over time,
bars for a mix or ageing buckets in their own order, a short table for a ranking. Key figures come first (latest period with
the change on the one before; totals only where the rows are everything, never over a "top 15" list), the AI's observations
are gathered under Management attention as interpretations, and every answer's full table goes to the appendix. The layout
is worked out here, from the answers' metadata - not by the AI - so it is the same whatever the AI writes. Figures are still
computed by bi.resolve, and the summary by bi_ai.computed_narrative.

Audiences choose which groups are in the main part; groups left out go to the appendix, nothing is dropped."""
import re

GROUPS = ("kpis", "trend_mix", "profitability", "receivables", "attention")
AUDIENCES = {
    "CFO": ("kpis", "trend_mix", "profitability", "receivables", "attention"),
    "Finance controller": ("kpis", "trend_mix", "profitability", "receivables", "attention"),
    "Business owner": ("kpis", "trend_mix", "profitability", "attention"),
    "CEO": ("kpis", "trend_mix", "profitability", "attention"),
    "Sales leader": ("kpis", "trend_mix", "profitability", "attention"),
    "Operations leader": ("kpis", "trend_mix", "receivables", "attention"),
}
TITLES = {
    "kpis": ("Sales KPI overview", "The latest period with the change on the one before. A caution marks a period that may not be complete yet."),
    "trend_mix": ("Sales trend and mix", ""),
    "profitability": ("Customer and product profitability", "Rankings are short lists; the full lists are in the appendix."),
    "receivables": ("Receivables and collections", ""),
    "attention": ("Management attention", "Observations written by the AI are interpretations, and possible drivers are hypotheses until "
                                          "someone checks them. The report sets no owners or due dates."),
}
_RECEIVABLES = re.compile(r"outstanding|overdue|ageing|aging|receivable|collect|bounced|credit.?limit|days.?overdue|\bdue\b", re.I)
_PROFIT = re.compile(r"profit|margin|cogs|cost", re.I)
MAX_KPIS = 4
TOP_ROWS = 10
APPENDIX_ROWS = 50


def topic(contract: dict) -> str:
    """trend_mix / profitability / receivables, from the question and the column names."""
    text = contract.get("question", "") + " " + " ".join(c["name"] for c in contract["columns"])
    if _RECEIVABLES.search(text):
        return "receivables"
    if any(c["semantic_type"] == "time" for c in contract["columns"]):
        return "trend_mix"
    if _PROFIT.search(text):
        return "profitability"
    return "trend_mix"


def _main_measure(contract: dict) -> dict | None:
    """The figure the question is about: an amount whose name shares words with the question, else the first amount."""
    cols = [c for c in contract["columns"] if c["semantic_type"] in ("currency", "quantity", "number", "percentage")]
    if not cols:
        return None
    words = set(re.findall(r"[a-z]+", contract.get("question", "").lower()))
    rank = {"currency": 0, "quantity": 1, "number": 2, "percentage": 3}
    return max(cols, key=lambda c: (len(words & set(c["name"].lower().split("_"))), -rank[c["semantic_type"]], -cols.index(c)))


def _dims(contract: dict) -> list[dict]:
    return [c for c in contract["columns"] if c["semantic_type"] in ("category", "identifier", "time")]


def _label(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


def _layout(span: int, order: int) -> dict:
    return {"column_span": span, "order": order}


def _parts(n: int, rid: str, k: dict) -> tuple[list[dict], list[dict]]:
    """(key figure components, the one visual) for answer number n."""
    q = (k.get("question") or "").rstrip("?")
    main = _main_measure(k)
    time = next((c for c in k["columns"] if c["semantic_type"] == "time"), None)
    cat = next((c for c in k["columns"] if c["semantic_type"] in ("category", "identifier")), None)
    complete = not k.get("limit") and not k.get("truncated")
    kpis, visual = [], []
    if not main:
        return kpis, [{"component_id": f"x_table_{n}", "type": "table", "title": q, "layout": _layout(12, 1),
                       "data": {"result_id": rid, "columns": [c["name"] for c in k["columns"]], "max_rows": TOP_ROWS}}]
    if time:
        amounts = [c for c in k["columns"] if c["semantic_type"] in ("currency", "quantity") and c.get("additive")][:2]
        for i, c in enumerate(amounts or [main]):
            kpis.append({"component_id": f"x_kpi_{n}_{i}", "type": "kpi", "title": f"{_label(c['name'])} (latest {time['name'].replace('_', ' ')})",
                         "data": {"result_id": rid, "value_column": c["name"], "aggregation": "latest", "comparison": "previous_period"},
                         "layout": _layout(3, 0)})
        visual.append({"component_id": f"x_trend_{n}", "type": "line_chart", "title": f"{_label(main['name'])} by {time['name'].replace('_', ' ')}",
                       "data": {"result_id": rid, "x_column": time["name"], "series": [{"column": main["name"], "label": _label(main["name"])}]},
                       "layout": _layout(12, 1)})
        return kpis, visual
    ranked = bool(k.get("limit")) or (cat is not None and cat.get("distinct", 0) > 12) or len(_dims(k)) > 1
    if cat is not None and not ranked and main.get("additive") is not False:
        if complete and main["semantic_type"] == "currency" and main.get("additive"):
            kpis.append({"component_id": f"x_kpi_{n}_0", "type": "kpi", "title": f"Total {main['name'].replace('_', ' ')}",
                         "data": {"result_id": rid, "value_column": main["name"], "aggregation": "sum"}, "layout": _layout(3, 0)})
        buckets = bool(cat.get("ranges"))
        visual.append({"component_id": f"x_bars_{n}", "type": "bar_chart",
                       "title": f"{_label(main['name'])} by {cat['name'].replace('_', ' ')}",
                       "data": {"result_id": rid, "x_column": cat["name"], "series": [{"column": main["name"], "label": _label(main["name"])}],
                                "orientation": "vertical" if buckets else "horizontal", "sort": "none" if buckets else "desc", "limit": 12},
                       "layout": _layout(12, 1)})
        return kpis, visual
    # a ranking or a list: a short table, and a total only when the rows are everything
    amounts = [c for c in k["columns"] if c["semantic_type"] == "currency" and c.get("additive")]
    if complete and amounts and topic(k) == "receivables":
        kpis.append({"component_id": f"x_kpi_{n}_0", "type": "kpi", "title": f"Total {main['name'].replace('_', ' ')}",
                     "data": {"result_id": rid, "value_column": main["name"], "aggregation": "sum"}, "layout": _layout(3, 0)})
    visual.append({"component_id": f"x_table_{n}", "type": "table", "title": q,
                   "data": {"result_id": rid, "columns": [c["name"] for c in k["columns"]], "max_rows": TOP_ROWS},
                   "layout": _layout(12, 1)})
    return kpis, visual


def executive(spec: dict, contracts: dict, audience: str = "") -> dict:
    """The grouped report built from a checked specification (its title, period, AI observations) and the answers' contracts.
    Returns a specification for bi.validate; the server adds the executive summary (bi_ai.computed_narrative)."""
    main_groups = AUDIENCES.get(audience, AUDIENCES["CFO"])
    groups = {g: [] for g in GROUPS}
    kpis = []
    for n, (rid, k) in enumerate(contracts.items(), 1):
        if rid not in (spec.get("source_result_ids") or contracts):
            continue
        k_parts, visual = _parts(n, rid, k)
        kpis += k_parts
        groups[topic(k)] += visual
    seen_cols = set()
    for c in kpis:                                      # one card per figure; the most useful first
        key = c["data"]["value_column"]
        if key not in seen_cols and len(groups["kpis"]) < MAX_KPIS:
            seen_cols.add(key)
            groups["kpis"].append(c)
    result_of = {c["component_id"]: (c.get("data") or {}).get("result_id") for s in spec.get("sections", []) for c in s["components"]}

    def repoint(ev):                                    # evidence on a replaced component now points at its answer
        out = []
        for e in ev or []:
            e = result_of.get(e) or e
            if e not in out:
                out.append(e)
        return out
    words = []
    for s in spec.get("sections", []):                  # what the AI and people wrote: observations for management
        for c in s["components"]:
            if c["type"] in ("text_insight", "recommendations", "executive_summary") and not c["component_id"].startswith("computed_"):
                c = {**c, "evidence": repoint(c.get("evidence"))} if "evidence" in c else dict(c)
                if c.get("items"):
                    c["items"] = [{**it, "evidence": repoint(it.get("evidence"))} for it in c["items"]]
                words.append(c)
    said, unique = set(), []
    for c in words:                                     # the same remark about several answers is made once
        key = (c.get("text") or "") + "|".join(it["text"] for it in c.get("items") or [])
        if key in said:
            continue
        said.add(key)
        unique.append(c)
    groups["attention"] = [{**c, "layout": _layout(12, i)} for i, c in enumerate(unique)]
    sections, appendix = [], []
    for g in GROUPS:
        if not groups[g]:
            continue
        title, desc = TITLES[g]
        comps = [{**c, "layout": {**c["layout"], "order": i}} for i, c in enumerate(groups[g])]
        if g in main_groups:
            sections.append({"section_id": f"x_{g}", "title": title, "description": desc, "components": comps, "role": "main"})
        elif g != "kpis":
            appendix.append({"section_id": f"x_more_{g}", "title": f"Appendix: {title.lower()}", "description": "", "components": comps, "role": "appendix"})
    tables = []
    for n, (rid, k) in enumerate(contracts.items(), 1):
        tables.append({"component_id": f"x_detail_{n}", "type": "table", "title": (k.get("question") or rid).rstrip("?"),
                       "data": {"result_id": rid, "columns": [c["name"] for c in k["columns"]], "max_rows": APPENDIX_ROWS,
                                "total_row": bool(not k.get("limit") and any(c.get("additive") for c in k["columns"]))},
                       "layout": _layout(12, len(tables))})
    appendix.append({"section_id": "x_appendix", "title": "Appendix: the answers in detail",
                     "description": f"Each answer's rows (at most {APPENDIX_ROWS} per answer), as the main part used them.", "components": tables, "role": "appendix"})
    return {"schema_version": spec.get("schema_version", "1.0"), "title": spec.get("title"), "description": spec.get("description", ""),
            "audience": spec.get("audience") or audience, "reporting_period": spec.get("reporting_period") or {},
            "source_result_ids": spec.get("source_result_ids") or list(contracts), "theme": spec.get("theme"), "layout": "executive",
            "sections": sections + appendix}


def concentration(contract: dict, rows: list[list]) -> str | None:
    """For a ranking of customers or products by an amount: how much of the listed total the top five make up. Said of the
    rows listed, since a top-N list does not hold everything."""
    cat = next((i for i, c in enumerate(contract["columns"]) if c["semantic_type"] in ("category", "identifier")), None)
    main = _main_measure(contract)
    amt = next((i for i, c in enumerate(contract["columns"]) if c["semantic_type"] == "currency" and c.get("additive")), None)
    if main and main["semantic_type"] == "currency" and main.get("additive"):
        amt = contract["columns"].index(main)
    if cat is None or amt is None or len(rows) < 6:
        return None
    vals = sorted((r[amt] for r in rows if isinstance(r[amt], (int, float)) and r[amt] > 0), reverse=True)
    total = sum(vals)
    if len(vals) < 6 or total <= 0:
        return None
    share = 100 * sum(vals[:5]) / total
    who = contract["columns"][cat]["name"].replace("_", " ")
    listed = f"the {len(rows)} listed" if contract.get("limit") or contract.get("truncated") else f"all {len(rows)}"
    return f"Concentration: the top 5 by {who} hold {share:.0f}% of the {contract['columns'][amt]['name'].replace('_', ' ')} of {listed}."
