"""Editing an AI report: parts added from an answer already in the report or from the editor's own answers (their queries are
copied on the server, never from the browser; someone else's answer is refused; an answer added but not used is not kept),
and KPI cards whose details (period, change, definition, source, notes) the editor leaves off - on screen, PDF and deck."""
import io

from tests.conftest import H
from tests.test_bi_pilot import _pdf_text, fmcg  # noqa: F401
from tests.test_platform import ask


def _report(fmcg):  # noqa: F811
    c, runs = fmcg["c"], fmcg["runs"]
    ids = [f"r{r['id']}" for r in list(runs.values())[:2]]
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": ids, "layout": "executive"}).json()
    return c.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": ids}).json()["id"]


def test_parts_can_be_added_from_the_editors_own_answers_only(fmcg):  # noqa: F811
    from tests.test_reports import _login
    c, runs, conn, model = fmcg["c"], fmcg["runs"], fmcg["conn"], fmcg["model"]
    rid = _report(fmcg)
    rep = c.get(f"/api/bi/reports/{rid}").json()
    extra = f"r{runs['Which customers have overdue balances above 60 days?']['id']}"
    unused = f"r{runs['What is outstanding receivables by ageing bucket?']['id']}"
    spec = rep["spec"]
    spec["sections"][1]["components"].append({"component_id": "u_kpi_1", "type": "kpi", "title": "Overdue over 60 days",
                                              "data": {"result_id": extra, "value_column": "overdue_over_60_days", "aggregation": "sum"},
                                              "layout": {"column_span": 3, "order": 9}, "format": {"hide": ["source", "definition", "bogus"]}})
    spec["sections"].append({"section_id": "u_section_1", "title": "Notes from finance", "role": "main", "components": [
        {"component_id": "u_text_2", "type": "text_insight", "kind": "recommendation", "text": "Chase the largest overdue balances first.",
         "evidence": [extra], "source": "user", "layout": {"column_span": 12, "order": 0}}]})
    pv = c.post(f"/api/bi/reports/{rid}/preview", headers=H, json={"spec": spec, "result_ids": [extra, unused]}).json()
    assert extra in pv["results"] and pv["values"]["u_kpi_1"]["value"] > 0 and not pv["errors"]
    saved = c.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": spec, "result_ids": [extra, unused], "note": "added a KPI"}).json()
    from app.db import SessionLocal
    from app.models import Report
    with SessionLocal() as db:
        r = db.get(Report, rid)
        assert extra in r.sources and unused not in r.sources                        # added and used: kept; added only: not
        assert r.sources[extra]["sql"] == runs["Which customers have overdue balances above 60 days?"]["final_sql"]
    kpi = next(cc for s in saved["spec"]["sections"] for cc in s["components"] if cc["component_id"] == "u_kpi_1")
    assert kpi["format"]["hide"] == ["definition", "source"]                        # unknown choices are dropped
    note = next(cc for s in saved["spec"]["sections"] for cc in s["components"] if cc["component_id"] == "u_text_2")
    assert note["items"][0]["source"] == "user"
    other, _ = _login(c, "editing-other@test.local")
    mine = ask(other, conn["id"], model, "What is monthly net sales?")["run"]
    bad = c.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": spec, "result_ids": [f"r{mine['id']}"]})
    assert bad.status_code == 400 and "not found among your questions" in bad.text   # someone else's answer: refused


def test_kpi_details_left_off_stay_off_in_the_pdf_and_deck(fmcg):  # noqa: F811
    c = fmcg["c"]
    rid = _report(fmcg)
    rep = c.get(f"/api/bi/reports/{rid}").json()
    spec = rep["spec"]
    kpis = [cc for s in spec["sections"] for cc in s["components"] if cc["type"] == "kpi"]
    assert kpis and any(rep["values"][k["component_id"]].get("previous") for k in kpis)
    before = _pdf_text(c.get(f"/api/bi/reports/{rid}/pdf").content)
    assert "▲" in before or "▼" in before
    for k in kpis:
        k["format"] = {**k.get("format", {}), "hide": ["change", "notes"]}
    c.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": spec})
    after = _pdf_text(c.get(f"/api/bi/reports/{rid}/pdf").content)
    assert "▲" not in after and "▼" not in after
    from pptx import Presentation
    deck = Presentation(io.BytesIO(c.get(f"/api/bi/reports/{rid}/pptx").content))
    words = " ".join(sh.text_frame.text for s in deck.slides for sh in s.shapes if sh.has_text_frame)
    assert "▲" not in words and "▼" not in words
