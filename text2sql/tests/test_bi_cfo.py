"""Part F: the grouped CFO review - a short main part ordered for a finance reader (executive summary, KPI overview, trend and
mix, profitability, receivables, management attention, definitions and caveats) with the detail in an appendix; a 3-5 page PDF
and a 5-8 slide deck, each with the appendix only on request; a preview of the slides before downloading. The grouping is
the server's (the same whatever the AI writes), totals are never taken over a "top N" list, and the AI still sees names only."""
import io
import json

import pytest

from tests.conftest import H
from tests.test_bi_pilot import _pdf_text, fmcg  # noqa: F401  (fixture)

MAIN = ["Executive summary", "Sales KPI overview", "Sales trend and mix", "Customer and product profitability",
        "Receivables and collections", "Management attention"]


def _gen(c, ids, **kw):
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": ids, **kw}).json()
    assert gen["valid"], gen["errors"]
    return gen


@pytest.fixture(scope="module")
def cfo(fmcg):  # noqa: F811
    c = fmcg["c"]
    ids = [f"r{r['id']}" for r in fmcg["runs"].values()]
    gen = _gen(c, ids, template="cfo_review", audience="CFO")
    rid = c.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    return {**fmcg, "gen": gen, "id": rid, "ids": ids}


def _main(spec):
    return [s for s in spec["sections"] if s["role"] == "main"]


def test_the_review_is_grouped_by_topic_not_one_part_per_question(cfo):
    spec, ids = cfo["gen"]["spec"], cfo["ids"]
    assert spec["layout"] == "executive" and [s["title"] for s in _main(spec)] == MAIN
    visuals = [c for s in _main(spec) for c in s["components"] if c["type"] == "table" or c["type"].endswith("_chart")]
    assert sorted(c["data"]["result_id"] for c in visuals) == sorted(ids)              # every answer shown once, with one visual
    assert not any(c["type"] == "donut_chart" for c in visuals)
    appendix = [s for s in spec["sections"] if s["role"] == "appendix"]
    assert appendix and sorted(c["data"]["result_id"] for s in appendix for c in s["components"]) == sorted(ids)
    tables = {c["data"]["result_id"]: c for s in _main(spec) for c in s["components"] if c["type"] == "table"}
    from app import bi
    assert all(t["data"]["max_rows"] == bi.MAX_TABLE_ROWS for t in tables.values())     # every row (owner: not just 10)


def test_key_figures_are_never_totals_of_a_top_n_list(cfo):
    gen, runs = cfo["gen"], cfo["runs"]
    kpis = [c for s in gen["spec"]["sections"] for c in s["components"] if c["type"] == "kpi"]
    limited = {f"r{r['id']}" for q, r in runs.items() if gen["results"][f"r{r['id']}"]["contract"]["limit"]}
    assert limited                                                                       # "top 15 customers by gross profit"
    assert not [k for k in kpis if k["data"]["result_id"] in limited and k["data"]["aggregation"] == "sum"]
    titles = [k["title"] for k in kpis]
    assert titles[0].startswith("Net sales (latest") and "Total outstanding" in titles and len(kpis) <= 4
    first = gen["values"][kpis[0]["component_id"]]
    assert first["previous"]["change_pct"] is not None                                   # month on month


def test_the_executive_summary_has_three_to_five_findings_and_says_who_wrote_what(cfo):
    spec = cfo["gen"]["spec"]
    summary = _main(spec)[0]
    found = next(c for c in summary["components"] if c["component_id"] == "computed_key_figures")
    assert 3 <= len(found["items"]) <= 5 and all(it["source"] == "computed" for it in found["items"])
    assert any(it["text"].startswith("Concentration: the top 5 by customer name hold") and "gross profit of the 15 listed" in it["text"]
               for it in found["items"])                                                 # said of the listed rows, not of everything
    attention = next(s for s in spec["sections"] if s["title"] == "Management attention")
    assert all(c.get("source") == "ai" or all(it.get("source") == "ai" for it in c.get("items") or []) for c in attention["components"])
    texts = [c.get("text") for c in attention["components"]]
    assert len(texts) == len(set(texts))                                                 # the same remark is made once
    assert "hypotheses" in attention["description"]
    sent = json.dumps(cfo["gen"]["generation"]["ai_saw"])
    assert "City Fresh Mart" not in sent                                                 # still names only for the AI


def test_the_pdf_has_a_short_main_part_with_the_appendix_on_request(cfo):
    import pypdfium2
    c, rid = cfo["c"], cfo["id"]
    short = c.get(f"/api/bi/reports/{rid}/pdf").content
    full = c.get(f"/api/bi/reports/{rid}/pdf", params={"appendix": True}).content
    n_short, n_full = len(pypdfium2.PdfDocument(short)), len(pypdfium2.PdfDocument(full))
    assert 3 <= n_short <= 9 and n_full > n_short                     # every table row is printed, so longer than the old 3-5 pages
    text = _pdf_text(short)
    at = [text.index(t) for t in MAIN + ["Definitions and caveats", "Source and as-of"]]
    assert at == sorted(at)                                                              # in the reading order of the review
    assert "Appendix" not in text and "Appendix" in _pdf_text(full)
    assert "Illustrative" in text and "Page 1 of" in text
    acts = [i["detail"] for i in c.get("/api/admin/audit", params={"action": "bi.report_exported"}).json()["items"]]
    assert any(f"report #{rid}" in d and "pdf with appendix" in d for d in acts)


def test_the_deck_is_five_to_eight_slides_with_a_preview(cfo):
    from pptx import Presentation
    c, rid = cfo["c"], cfo["id"]
    deck = Presentation(io.BytesIO(c.get(f"/api/bi/reports/{rid}/pptx").content))
    full = Presentation(io.BytesIO(c.get(f"/api/bi/reports/{rid}/pptx", params={"appendix": True}).content))
    assert 5 <= len(deck.slides) <= 8 and len(full.slides) > len(deck.slides)
    plan = c.get(f"/api/bi/reports/{rid}/pptx", params={"outline": True}).json()["slides"]
    assert len(plan) == len(deck.slides) and [p["title"] for p in plan][1] == "Executive summary"
    assert [p["title"] for p in plan][-1] == "Definitions and caveats"
    with_app = c.get(f"/api/bi/reports/{rid}/pptx", params={"outline": True, "appendix": True}).json()["slides"]
    assert len(with_app) == len(full.slides) and "Appendix" in [p["title"] for p in with_app]
    words = " ".join(sh.text_frame.text for s in deck.slides for sh in s.shapes if sh.has_text_frame)
    assert "Illustrative" in words and "AI wrote no numbers" in words


def test_audiences_choose_what_is_in_the_main_part(cfo):
    gen = _gen(cfo["c"], cfo["ids"], layout="executive", audience="Sales leader")
    titles = [s["title"] for s in _main(gen["spec"])]
    assert "Receivables and collections" not in titles and "Customer and product profitability" in titles
    assert any(s["title"] == "Appendix: receivables and collections" for s in gen["spec"]["sections"])   # moved, not dropped


def test_the_one_part_per_answer_layout_is_unchanged(cfo):
    gen = _gen(cfo["c"], cfo["ids"][:2], template="sales_profit_receivables")
    assert gen["spec"]["layout"] == "standard" and all(s["role"] == "main" for s in gen["spec"]["sections"])
