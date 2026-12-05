"""Graph (Neo4j) answers in AI Powered BI Assistant reports against a real server: skipped unless T2S_TEST_NEO4J is set (see
test_neo4j_live.py). A report holding a graph is re-run for whoever opens it (Cypher guard, masking, company isolation), drawn
as a graph, exported to PDF / PowerPoint / Excel / CSV, and emailed on a schedule; a person with row filters (which cannot be
applied to Cypher) gets nothing rather than an unfiltered graph."""
import datetime as dt
import email
import os
import subprocess
from email import policy

import pytest

from tests.conftest import H
from tests.test_bi_schedule import SMTP_PORT, _attachment, _pdf_text, _run_with_sink
from tests.test_platform import ask
from tests.test_reports import _login

URI = os.environ.get("T2S_TEST_NEO4J")


@pytest.fixture(scope="module")
def greport(admin, fake_llm):
    if not URI:
        pytest.skip("T2S_TEST_NEO4J not set")
    client, _, model = admin
    cfg = {"uri": URI, "username": os.environ.get("T2S_TEST_NEO4J_USER", ""), "password": os.environ.get("T2S_TEST_NEO4J_PASSWORD", "")}
    conn = client.post("/api/connections", headers=H, json={"name": "Report graph", "db_type": "neo4j", "config": cfg}).json()["id"]
    client.post(f"/api/connections/{conn}/sync", headers=H)
    run = ask(client, conn, model, "who knows whom")["run"]
    assert run["graph"]["nodes"]
    gen = client.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{run['id']}"], "title": "Graph review", "layout": "executive"}).json()
    types = [c["type"] for s in gen["spec"]["sections"] for c in s["components"]]
    assert "graph_chart" in types and "table" in types, gen.get("errors")
    rid = client.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    state = {"c": client, "id": rid, "conn": conn, "run": run, "gen": gen}
    yield state
    client.delete(f"/api/reports/{rid}", headers=H)
    if state.get("sender"):
        client.delete(f"/api/admin/senders/{state['sender']}", headers=H)
    client.delete(f"/api/connections/{conn}", headers=H)


def test_the_report_holds_the_graph_and_asks_the_ai_nothing_about_values(greport):
    c, gen = greport["c"], greport["gen"]
    comp = next(x for s in gen["spec"]["sections"] for x in s["components"] if x["type"] == "graph_chart")
    g = gen["values"][comp["component_id"]]["graph"]
    assert {r["type"] for r in g["rels"]} == {"KNOWS"} and g["nodes"]
    view = c.get(f"/api/bi/reports/{greport['id']}").json()
    assert view["status"] == "ok" and view["values"][comp["component_id"]]["graph"]["nodes"]
    assert view["results"][f"r{greport['run']['id']}"]["contract"]["graph"]["relationship_types"] == ["KNOWS"]


def test_pdf_deck_excel_and_csv_show_the_graph_readably(greport, tmp_path):
    c, rid, run = greport["c"], greport["id"], greport["run"]
    pdf = c.get(f"/api/bi/reports/{rid}/pdf?appendix=true")
    assert pdf.status_code == 200
    f = tmp_path / "g.pdf"
    f.write_bytes(pdf.content)
    text = _pdf_text(pdf.content)
    assert "(Person)" in text and '"props"' not in text
    imgs = subprocess.run(["pdfimages", "-list", str(f)], capture_output=True, text=True).stdout.strip().splitlines()
    assert len(imgs) >= 3
    deck = c.get(f"/api/bi/reports/{rid}/pptx?appendix=true")
    assert deck.status_code == 200
    from pptx import Presentation
    import io
    prs = Presentation(io.BytesIO(deck.content))
    assert any(sh.shape_type == 13 for s in prs.slides for sh in s.shapes)            # a picture: the graph
    x = c.get(f"/api/bi/reports/{rid}/export.xlsx")
    from openpyxl import load_workbook
    wb = load_workbook(io.BytesIO(x.content))
    cells = [str(cell.value) for ws in wb.worksheets[1:] for row in ws.iter_rows() for cell in row if cell.value]
    assert any(v.startswith("(Person)") for v in cells) and not any(v.startswith('{"id"') for v in cells)
    csv = c.get(f"/api/bi/reports/{rid}/export.csv?result=r{run['id']}").content.decode("utf-8-sig")
    assert "(Person)" in csv and '"props"' not in csv


def test_a_dashboard_can_hold_a_graph(greport):
    c, run = greport["c"], greport["run"]
    d = c.post("/api/bi/dashboard-draft", headers=H, json={"result_ids": [f"r{run['id']}"], "title": "Graph board"}).json()
    types = [x["type"] for s in d["spec"]["sections"] for x in s["components"]]
    assert "graph_chart" in types and not d["errors"] and d["spec"]["filters"] == []
    saved = c.post("/api/bi/reports", headers=H, json={"spec": d["spec"], "result_ids": d["result_ids"]})
    assert saved.status_code == 200, saved.text
    opened = c.get(f"/api/bi/reports/{saved.json()['id']}").json()
    assert opened["status"] == "ok" and any(v.get("graph") for v in opened["values"].values())
    c.delete(f"/api/reports/{saved.json()['id']}", headers=H)


def test_a_person_with_row_filters_gets_no_graph_not_an_unfiltered_one(greport):
    c, conn, rid = greport["c"], greport["conn"], greport["id"]
    v, vid = _login(c, "graph-filtered@test.local", name="Fiona Filter")
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": conn, "table_name": "Person", "condition": "name = 'Ann'", "scope": "user", "user_id": vid})
    if f.status_code != 200:
        pytest.skip("this server version does not accept a filter on a graph label: " + f.text[:100])
    try:
        # the filtered person is allowed to see the report, but it cannot be run for them
        assert c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": vid, "can_edit": False}]}).status_code == 200
        out = v.get(f"/api/bi/reports/{rid}")
        body = out.json() if out.status_code == 200 else {}
        assert out.status_code == 200, (out.status_code, out.text[:200])
        assert body["status"] in ("failed", "partial") and body["problems"], body["status"]
        assert not any(x.get("graph") for x in (body.get("values") or {}).values())
    finally:
        c.delete(f"/api/admin/filters/{f.json()['id']}", headers=H)


def test_a_scheduled_email_carries_the_graph(greport):
    from app import reporting
    from app.db import SessionLocal
    from app.models import Report
    c, rid = greport["c"], greport["id"]
    sender = c.post("/api/admin/senders", headers=H, json={"label": "Graph mailbox", "from_email": "g@test.local", "mode": "smtp",
                                                           "host": "127.0.0.1", "port": SMTP_PORT}).json()
    greport["sender"] = sender["id"]
    s = c.put(f"/api/reports/{rid}/schedule", headers=H, json={"enabled": True, "frequency": "weekly", "weekday": 0, "time": "08:00", "tz": "UTC",
                                                               "sender_id": sender["id"], "recipients": ["board@outside.test"], "email_subject": "{{report_title}}"})
    assert s.status_code == 200, s.text

    def fire():
        with SessionLocal() as db:
            db.get(Report, rid).next_run_at = dt.datetime.utcnow() - dt.timedelta(minutes=1)
            db.commit()
        assert reporting.run_due() >= 1
    inbox = _run_with_sink(fire)
    mine = [e for e in inbox if e.rcpt_tos == ["board@outside.test"]]
    assert len(mine) == 1
    pdf = _attachment(mine[0])
    assert "Graph review" in _pdf_text(pdf) and '"props"' not in _pdf_text(pdf)      # the table is in the appendix; the picture is in the main part
    import tempfile
    with tempfile.NamedTemporaryFile(suffix=".pdf") as t:
        t.write(pdf)
        t.flush()
        listing = subprocess.run(["pdfimages", "-list", t.name], capture_output=True, text=True).stdout.strip().splitlines()
    assert len(listing) >= 3
    assert email.message_from_bytes(mine[0].content, policy=policy.default)["subject"] == "Graph review"
    assert c.get(f"/api/bi/reports/{rid}/refreshes").json()[0]["status"] == "ok"


def test_describe_a_dashboard_for_a_graph_data_model(greport):
    """The New dashboard window ("Propose with AI") used to refuse graph data models."""
    c, conn = greport["c"], greport["conn"]
    plan = c.post("/api/bi/dashboard-plan", headers=H, json={"goal": "Analyse who knows whom and where people work", "connection_ids": [conn]})
    assert plan.status_code == 200, plan.text
    assert all(it["connection_id"] == conn for it in plan.json()["items"])       # the stand-in model proposes nothing here; a real one does
    built = c.post("/api/bi/dashboard-build", headers=H, json={"title": "People board", "items": [
        {"question": "who knows whom", "connection_id": conn, "visual": "graph"},
        {"question": "people at companies", "connection_id": conn, "visual": "table"}]})
    assert built.status_code == 200, built.text
    body = built.json()
    types = [x["type"] for s in body["spec"]["sections"] for x in s["components"]]
    assert "graph_chart" in types and types.count("table") >= 2 and not body["errors"] and body["spec"]["filters"] == []
    saved = c.post("/api/bi/reports", headers=H, json={"spec": body["spec"], "result_ids": body["result_ids"]})
    assert saved.status_code == 200, saved.text
    c.delete(f"/api/reports/{saved.json()['id']}", headers=H)


def test_dashboard_filter_lists_the_values_of_a_graph_property(greport):
    """Choosing Person -> name for a filter on a graph data model lists the names (read with the viewer's own access)."""
    c = greport["c"]
    out = c.post("/api/bi/filter-values", headers=H, json={"kind": "values", "links": [{"source_id": greport["conn"], "table": "Person", "column": "name"}]}).json()
    assert not out["problems"], out
    assert len(out["values"]) >= 3 and all(isinstance(v, str) for v in out["values"])
    cols = c.get(f"/api/bi/columns?source_ids={greport['conn']}").json()[0]["tables"]
    assert any(t["table"] == "Person" and any(x["name"] == "name" for x in t["columns"]) for t in cols)


def test_a_filter_narrows_a_graph_answer_in_memory():
    from app import dashfilter
    n = lambda i, name: {"id": i, "labels": ["Person"], "props": {"name": name}}
    res = {"graph": {"nodes": [n("1", "Ann"), n("2", "Bob"), {"id": "3", "labels": ["Company"], "props": {"name": "Ann"}}, n("4", "Cara"), n("5", "Dev")],
                     "rels": [{"id": "r1", "type": "KNOWS", "start": "1", "end": "2", "props": {}},
                              {"id": "r2", "type": "WORKS_AT", "start": "1", "end": "3", "props": {}},
                              {"id": "r3", "type": "KNOWS", "start": "2", "end": "4", "props": {}},
                              {"id": "r4", "type": "KNOWS", "start": "2", "end": "3", "props": {}}]},
           "rows": [['{"id": "1", "labels": ["Person"], "props": {"name": "Ann"}}'], ['{"id": "2", "labels": ["Person"], "props": {"name": "Bob"}}'],
                    ['{"id": "4", "labels": ["Person"], "props": {"name": "Cara"}}']]}
    link = [{"source_id": 1, "table": "Person", "column": "name"}]
    assert dashfilter.neo4j_apply(res, link, {"kind": "values"}, {"values": ["Ann"]})
    assert [x["id"] for x in res["graph"]["nodes"]] == ["1", "2", "3"]     # Ann and her direct connections; Cara (Bob's friend) and Dev (alone) go
    assert [r["id"] for r in res["graph"]["rels"]] == ["r1", "r2"]         # only the relationships that touch Ann
    assert len(res["rows"]) == 2
    none = {"graph": {"nodes": [{"id": "9", "labels": ["Company"], "props": {"name": "Acme"}}], "rels": []}, "rows": []}
    assert dashfilter.neo4j_apply(none, link, {"kind": "values"}, {"values": ["Ann"]}) and len(none["graph"]["nodes"]) == 1   # no Person in it: untouched
    assert not dashfilter.neo4j_apply(res, link, {"kind": "year"}, {"years": [2024]})     # only value filters apply
