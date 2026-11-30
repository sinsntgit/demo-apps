"""Where an answer came from, and the FMCG sample's relationships.

The rules: every answer says whether its SQL was written now by the AI model, is the same SQL as a verified example, was edited
by a person, or came from a model marked as a demo stand-in - decided on the server, shown to results-only people too. The FMCG
sample ships with the invoice-payment join confirmed, the misleading payment-to-line join rejected, and its business entities."""
from tests.conftest import H
from tests.test_platform import ask


def _fmcg(c):
    return next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")


def test_live_verified_and_edited_answers_are_labelled(admin):
    c, conn, model = admin
    fm = _fmcg(c)
    verified = ask(c, fm["id"], model, "What is monthly net sales?")["run"]
    assert verified["answer_source"]["kind"] == "verified" and verified["answer_source"]["example"] == "What is monthly net sales?"
    live = ask(c, conn, model, "How many orders by status?")["run"]                    # retail: not a verified example
    assert live["answer_source"]["kind"] == "live" and "Fake" in live["answer_source"]["label"]
    edited = c.post(f"/api/chat/runs/{live['id']}/execute", headers=H, json={"sql": "SELECT status FROM orders GROUP BY status"}).json()
    assert edited["answer_source"]["kind"] == "edited"


def test_a_demo_stand_in_is_labelled_on_every_answer(admin):
    c, conn, _ = admin
    demo = c.post("/api/admin/models", headers=H, json={"name": "Demo stand-in", "provider": "openai_compatible", "model_id": "fake-1",
                                                        "base_url": next(m for m in c.get("/api/admin/models").json()["models"] if m["name"] == "Fake")["base_url"],
                                                        "is_demo": True}).json()
    try:
        assert next(m for m in c.get("/api/admin/models").json()["models"] if m["id"] == demo["id"])["is_demo"]
        run = ask(c, _fmcg(c)["id"], demo["id"], "What is monthly net sales?")["run"]
        assert run["answer_source"]["kind"] == "demo"                                    # even when the SQL is a verified example
    finally:
        c.delete(f"/api/admin/models/{demo['id']}", headers=H)


def test_results_only_people_get_results_without_technical_details(admin):
    """Owner's decision: a person set to "results only" sees the figures and what they cover - not which AI model wrote the
    query, where the answer came from, how long it took, the explanation of the query, or the measure definitions."""
    from tests.test_reports import _login
    c, conn, model = admin
    v, vid = _login(c, "source-resultsonly@test.local")
    row = next(u for u in c.get("/api/admin/users").json() if u["id"] == vid)
    c.put(f"/api/admin/users/{vid}", headers=H, json={**row, "show_sql": False})
    run = ask(v, _fmcg(c)["id"], model, "What is net sales and gross margin by channel?")["run"]
    assert run["status"] == "success" and run["rows"] and run["final_sql"] == ""
    assert run["answer_source"] is None and run["model_label"] == "" and run["explanation"] == "" and run["measures"] == []
    assert run["llm_ms"] == 0 and run["cost"] == 0
    calc = run["calculation"]
    assert "model" not in calc and "source" not in calc and calc["measures"] == [] and calc["exclusions"] == []
    assert calc["period"] and calc["run_id"] == run["id"]                                       # what the figures cover stays
    again = c.get(f"/api/chat/conversations/{run['conversation_id']}").json()                     # the owner sees it all
    mine = ask(c, _fmcg(c)["id"], model, "What is net sales and gross margin by channel?")["run"]
    assert mine["answer_source"] and mine["model_label"] and mine["measures"] and again


def test_fmcg_sample_relationships_and_entities(admin):
    c, _, model = admin
    fm = _fmcg(c)
    g = c.get(f"/api/graph/{fm['id']}").json()
    edges = {(e["left_table"], e["right_table"]): e for e in g["edges"]}
    pay = edges.get(("payments", "invoices")) or edges.get(("invoices", "payments"))
    assert pay and pay["status"] == "confirmed"
    lines = edges.get(("payments", "invoice_lines")) or edges.get(("invoice_lines", "payments"))
    assert lines and lines["status"] == "rejected"
    names = {e["name"] for e in g["entities"]}
    assert {"Customer", "Product", "Invoice", "Payment"} <= names
    run = ask(c, fm["id"], model, "What is outstanding receivables by ageing bucket?")["run"]
    assert run["context"]["join_paths"] >= 1 and "Invoice" in run["context"]["entities"]


def test_sample_graph_is_applied_once_and_survives_a_rebuild(admin):
    from app import graph, main
    from app.db import SessionLocal
    from app.models import Connection, GraphEdge
    c, _, _ = admin
    fm = _fmcg(c)
    main.add_sample_graph("fmcg_training.json", c.get("/api/auth/me").json()["company"]["id"])     # a second start: nothing changes
    with SessionLocal() as db:
        conn = db.get(Connection, fm["id"])
        graph.rebuild(db, conn)
        db.commit()
        rows = [e for e in db.query(GraphEdge).filter(GraphEdge.left_connection_id == conn.id)
                if {e.left_table, e.right_table} == {"payments", "invoices"}]
        assert len(rows) == 1 and rows[0].status == "confirmed"
