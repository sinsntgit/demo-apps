"""The executive (grouped) report layout: a short main part ordered the way a finance reader reads, and the detail in an appendix.

Instead of one section per question (each with its KPI card, chart, donut and full table), every answer is placed by what it
is about - sales trend and mix, profitability, receivables - and shown once, with the visual that suits it: a line over time,
bars for a mix or ageing buckets in their own order, a short table for a ranking. Key figures come first (latest period with
the change on the one before; totals only where the rows are everything, never over a "top 15" list), the AI's observations
are gathered under Management attention as interpretations, and every answer's full table goes to the appendix. The layout
is worked out here, from the answers' metadata - not by the AI - so it is the same whatever the AI writes. Figures are still
computed by bi.resolve, and the summary by bi_ai.computed_narrative.

The sections come from the report industry (app/industries.py: FMCG/distribution, manufacturing, insurance, logistics, SaaS,
healthcare, retail, general, or a company's own); audiences choose which of them are in the main part and the others go to the
appendix - nothing is dropped."""
import re

ATTENTION = ("Management attention", "Observations written by the AI are interpretations, and possible drivers are hypotheses until "
                                     "someone checks them. The report sets no owners or due dates.")
KPI_DESC = "The latest period with the change on the one before. A caution marks a period that may not be complete yet."
MAX_KPIS = 4
ALL_ROWS = 500          # tables show every row of the answer (bi.MAX_TABLE_ROWS) - owner: "show all records, not just 10"
TOP_ROWS = APPENDIX_ROWS = ALL_ROWS


def topic(contract: dict, industry: dict | None = None) -> str:
    """The key of the industry section an answer belongs in (app/industries.py)."""
    from . import industries
    return industries.section_of(industry or industries.BUILT_IN[industries.DEFAULT], contract)["key"]


def _main_measure(contract: dict) -> dict | None:
    """The figure the question is about: an amount whose name shares words with the question, else the first amount."""
    cols = [c for c in contract["columns"] if c["semantic_type"] in ("currency", "quantity", "number", "percentage")]
    if not cols:
        return None
    words = set(re.findall(r"[a-z]+", contract.get("question", "").lower()))
    rank = {"currency": 0, "quantity": 1, "number": 2, "percentage": 3}

    def named(c):                                       # its column name and, when it has one, its approved measure's name
        return set(c["name"].lower().split("_")) | set(re.findall(r"[a-z]+", str((c.get("measure") or {}).get("name", "")).lower()))
    return max(cols, key=lambda c: (len(words & named(c)), -rank[c["semantic_type"]], -cols.index(c)))


def _dims(contract: dict) -> list[dict]:
    return [c for c in contract["columns"] if c["semantic_type"] in ("category", "identifier", "time")]


def _label(name: str) -> str:
    return name.replace("_", " ").strip().capitalize()


def _layout(span: int, order: int) -> dict:
    return {"column_span": span, "order": order}


def _parts(n: int, rid: str, k: dict, list_totals: bool = False) -> tuple[list[dict], list[dict]]:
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
    if complete and amounts and list_totals:            # a balance listed in full (outstanding, open claims, stock) adds up
        amount = main if main in amounts else amounts[0]   # only ever an amount - never a ratio or a price
        kpis.append({"component_id": f"x_kpi_{n}_0", "type": "kpi", "title": f"Total {amount['name'].replace('_', ' ')}",
                     "data": {"result_id": rid, "value_column": amount["name"], "aggregation": "sum"}, "layout": _layout(3, 0)})
    visual.append({"component_id": f"x_table_{n}", "type": "table", "title": q,
                   "data": {"result_id": rid, "columns": [c["name"] for c in k["columns"]], "max_rows": TOP_ROWS},
                   "layout": _layout(12, 1)})
    return kpis, visual


def executive(spec: dict, contracts: dict, audience: str = "", industry: dict | None = None) -> dict:
    """The grouped report built from a checked specification (its title, period, AI observations) and the answers' contracts,
    arranged by the industry's sections. Returns a specification for bi.validate; the server adds the executive summary."""
    from . import industries
    ind = industry or industries.BUILT_IN[industries.DEFAULT]
    sections_def = ind["sections"]
    groups = {s["key"]: [] for s in sections_def}
    kpis = []
    for n, (rid, k) in enumerate(contracts.items(), 1):
        if rid not in (spec.get("source_result_ids") or contracts):
            continue
        sec = industries.section_of(ind, k)
        k_parts, visual = _parts(n, rid, k, sec.get("list_totals", False))
        kpis += k_parts
        groups[sec["key"]] += visual
    first_words = [w for w in ind.get("kpi_words") or []]

    def kpi_rank(c):                                    # the industry's headline figures first, then in answer order
        name = c["data"]["value_column"].lower().replace("_", " ")
        return next((i for i, w in enumerate(first_words) if w in name), len(first_words))
    chosen, seen_cols = [], set()
    for c in sorted(kpis, key=kpi_rank):
        key = c["data"]["value_column"]
        if key not in seen_cols and len(chosen) < MAX_KPIS:
            seen_cols.add(key)
            chosen.append(c)
    result_of = {c["component_id"]: (c.get("data") or {}).get("result_id") for s in spec.get("sections", []) for c in s["components"]}

    def repoint(ev):                                    # evidence on a replaced component now points at its answer
        out = []
        for e in ev or []:
            e = result_of.get(e) or e
            if e not in out:
                out.append(e)
        return out
    words, said = [], set()
    for s in spec.get("sections", []):                  # what the AI and people wrote: observations for management
        for c in s["components"]:
            if c["type"] in ("text_insight", "recommendations", "executive_summary") and not c["component_id"].startswith("computed_"):
                c = {**c, "evidence": repoint(c.get("evidence"))} if "evidence" in c else dict(c)
                if c.get("items"):
                    c["items"] = [{**it, "evidence": repoint(it.get("evidence"))} for it in c["items"]]
                key = (c.get("text") or "") + "|".join(it["text"] for it in c.get("items") or [])
                if key not in said:                     # the same remark about several answers is made once
                    said.add(key)
                    words.append(c)
    ordered = lambda comps: [{**c, "layout": {**c["layout"], "order": i}} for i, c in enumerate(comps)]   # noqa: E731
    sections, appendix = [], []
    if chosen:
        sections.append({"section_id": "x_kpis", "title": ind.get("kpi_title") or "Key figures", "description": KPI_DESC,
                         "components": ordered(chosen), "role": "main"})
    for d in sections_def:
        comps = groups[d["key"]]
        if not comps:
            continue
        desc = d.get("description") or ""
        if industries.main_for(d, audience):
            sections.append({"section_id": f"x_{d['key']}", "title": d["title"], "description": desc, "components": ordered(comps), "role": "main"})
        else:
            appendix.append({"section_id": f"x_more_{d['key']}", "title": f"Appendix: {d['title'][:1].lower() + d['title'][1:]}", "description": desc,
                             "components": ordered(comps), "role": "appendix"})
    if words:
        sections.append({"section_id": "x_attention", "title": ATTENTION[0], "description": ATTENTION[1],
                         "components": [{**c, "layout": _layout(12, i)} for i, c in enumerate(words)], "role": "main"})
    tables = []
    for n, (rid, k) in enumerate(contracts.items(), 1):
        tables.append({"component_id": f"x_detail_{n}", "type": "table", "title": (k.get("question") or rid).rstrip("?"),
                       "data": {"result_id": rid, "columns": [c["name"] for c in k["columns"]], "max_rows": APPENDIX_ROWS,
                                "total_row": bool(not k.get("limit") and any(c.get("additive") for c in k["columns"]))},
                       "layout": _layout(12, len(tables))})
    appendix.append({"section_id": "x_appendix", "title": "Appendix: the answers in detail",
                     "description": "Each answer's rows in full, as the main part used them.", "components": tables, "role": "appendix"})
    return {"schema_version": spec.get("schema_version", "1.0"), "title": spec.get("title"), "description": spec.get("description", ""),
            "audience": spec.get("audience") or audience, "reporting_period": spec.get("reporting_period") or {},
            "source_result_ids": spec.get("source_result_ids") or list(contracts), "theme": spec.get("theme"), "layout": "executive",
            "industry": ind.get("key") or "", "sections": sections + appendix}


def concentration(contract: dict, rows: list[list]) -> str | None:
    """For a ranking of customers or products by an amount: how much of the listed total the top five make up. Said of the
    rows listed, since a top-N list does not hold everything."""
    cat = next((i for i, c in enumerate(contract["columns"]) if c["semantic_type"] in ("category", "identifier")), None)
    main = _main_measure(contract)
    amt = next((i for i, c in enumerate(contract["columns"]) if c["semantic_type"] == "currency" and c.get("additive")), None)
    if main and main["semantic_type"] == "currency" and main.get("additive"):
        amt = contract["columns"].index(main)
    if cat is None or amt is None or len(rows) < 10:               # concentration among a handful of categories says little
        return None
    vals = sorted((r[amt] for r in rows if isinstance(r[amt], (int, float)) and r[amt] > 0), reverse=True)
    total = sum(vals)
    if len(vals) < 10 or total <= 0:
        return None
    share = 100 * sum(vals[:5]) / total
    who = contract["columns"][cat]["name"].replace("_", " ")
    listed = f"the {len(rows)} listed" if contract.get("limit") or contract.get("truncated") else f"all {len(rows)}"
    return f"Concentration: the top 5 by {who} hold {share:.0f}% of the {contract['columns'][amt]['name'].replace('_', ' ')} of {listed}."
