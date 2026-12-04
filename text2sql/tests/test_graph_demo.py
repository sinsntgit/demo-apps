"""The bundled Neo4j demo graphs (sample_data/neo4j): the question files are valid read-only Cypher with usable analyses (always runs);
against a real server that holds the bank graph (T2S_TEST_NEO4J + T2S_TEST_NEO4J_BANK=1; load sample_data/neo4j/bank_risk_graph.cypher)
syncing a data model creates the verified examples and the demo chat, every predictive question gives a meaningful result, the
fraud burst is found, and the prompt asks for an analysis only when predictive capability is on."""
import json
import os

import pytest

from app import config, cypherguard, predict
from tests.conftest import H
from tests.test_platform import ask

URI, BANK = os.environ.get("T2S_TEST_NEO4J"), os.environ.get("T2S_TEST_NEO4J_BANK")
SPEC = config.BASE_DIR / "sample_data" / "neo4j" / "bank_risk_graph_questions.json"


def test_the_bank_question_file_is_valid():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    qs = spec["questions"]
    assert len({q["question"] for q in qs}) == len(qs) >= 10 and spec["chat_title"]
    kinds = set()
    for q in qs:
        assert cypherguard.check(q["cypher"]).cypher, q["question"]
        if q.get("analysis"):
            assert predict.clean_spec(q["analysis"]) == q["analysis"], q["question"]       # nothing is dropped as unknown
            kinds.add(q["analysis"]["type"])
        else:
            assert q["shows"] in ("graph", "chart", "table")
    assert kinds == {"forecast", "classification", "drivers", "regression", "clustering", "anomaly"}


def test_the_bank_cypher_file_is_repeatable_and_only_creates_the_demo():
    text = "\n".join(l for l in (config.BASE_DIR / "sample_data" / "neo4j" / "bank_risk_graph.cypher").read_text(encoding="utf-8").splitlines()
                     if not l.startswith("//"))
    assert "rand()" not in text and "DELETE" not in text.upper() and "DROP" not in text.upper()      # repeatable, never removes anything


def test_the_graph_prompt_asks_for_an_analysis_only_when_predictive_is_on():
    from app import engine
    for predictive, needle in ((True, '"analysis": <object as described above, or null>'), (False, '"analysis": null')):
        system = engine.CYPHER_SYSTEM.format(max_rows=100, analysis_key=', ' + needle if predictive else ', "analysis": null') + (
            engine.PREDICTIVE.format().replace("SQL", "Cypher") if predictive else "")
        assert (needle in system) and (("Predictive questions" in system) == predictive)


@pytest.fixture(scope="module")
def bank(admin, fake_llm):
    if not (URI and BANK):
        pytest.skip("T2S_TEST_NEO4J and T2S_TEST_NEO4J_BANK not set (load sample_data/neo4j/bank_risk_graph.cypher first)")
    client, _, model = admin
    cfg = {"uri": URI, "username": os.environ.get("T2S_TEST_NEO4J_USER", ""), "password": os.environ.get("T2S_TEST_NEO4J_PASSWORD", "")}
    conn = client.post("/api/connections", headers=H, json={"name": "Bank risk graph", "db_type": "neo4j", "config": cfg}).json()["id"]
    sync = client.post(f"/api/connections/{conn}/sync", headers=H).json()
    yield {"c": client, "conn": conn, "model": model, "sync": sync}
    client.delete(f"/api/connections/{conn}", headers=H)


def test_syncing_adds_the_demo_chat_with_every_question_answered(bank):
    c, conn = bank["c"], bank["conn"]
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    assert "demo chat" in bank["sync"].get("note", ""), bank["sync"]
    import time
    for _ in range(120):                                                   # prepared in the background after the sync
        convs = [x for x in c.get("/api/chat/conversations").json() if x["title"] == spec["chat_title"] and x["connection_id"] == conn]
        if convs:
            break
        time.sleep(0.5)
    assert len(convs) == 1
    full = c.get(f"/api/chat/conversations/{convs[0]['id']}").json()
    runs = full["runs"]
    assert [r["question"] for r in runs] == [q["question"] for q in spec["questions"]]
    assert all(r["status"] == "success" for r in runs), [(r["question"], r["error"]) for r in runs if r["status"] != "success"]
    by = {r["question"]: r for r in runs}
    assert by["Which customers are likely to churn? Predict it from their profile and activity"]["analysis"]["result"]["type"] == "classification"
    assert sum(1 for r in runs if r.get("analysis") and r["analysis"].get("result")) == 7
    assert by["Show the customers who share a device"]["graph"]["rels"]
    again = c.post(f"/api/connections/{conn}/sync", headers=H).json()
    assert "note" not in again                                                        # once per data model
    assert len([x for x in c.get("/api/chat/conversations").json() if x["title"] == spec["chat_title"] and x["connection_id"] == conn]) == 1
    assert c.get(f"/api/connections/{conn}/sample-questions").json()["questions"] == [q["question"] for q in spec["questions"]][:10]


def test_the_statistics_are_meaningful_and_find_the_planted_story(bank):
    c = bank["c"]
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    chat = next(x for x in c.get("/api/chat/conversations").json() if x["title"] == spec["chat_title"] and x["connection_id"] == bank["conn"])
    by = {r["question"]: r["analysis"]["result"] for r in c.get(f"/api/chat/conversations/{chat['id']}").json()["runs"] if r.get("analysis")}
    fc = by["Forecast the monthly value of transactions for the next 6 months"]
    assert "Holt-Winters" in " ".join(fc["narrative"]) or fc["metrics"][2]["value"] != "1.00×"             # better than a naive guess
    ch = by["Which customers are likely to churn? Predict it from their profile and activity"]
    assert next(m for m in ch["metrics"] if m["label"] == "ROC AUC")["value"] >= "0.8"
    rg = by["Predict how much each customer spends from their profile"]
    assert float(next(m for m in rg["metrics"] if m["label"] == "R²")["value"]) > 0.5
    days = " ".join(by["Which days had unusual transaction value?"]["narrative"])
    assert "2026-03-14" in days and "2025-11-01" in days                                                   # the fraud burst and the festive sale
    top = by["Which accounts behave unusually compared with the others?"]["tables"][0]
    ids = [r[0] for r in top["rows"]]                                                 # the most unusual accounts, most unusual first
    ring = [i for i in ids if i.split("-")[1] in {f"C{n}" for n in range(291, 298)}]
    assert len(ring) >= 5, ids                                                        # the seven customers who share a device and burst


def test_asking_a_predictive_graph_question_runs_the_statistics(bank):
    c = bank["c"]
    r = ask(c, bank["conn"], bank["model"], "Segment our customers into 4 groups by spend, activity and tenure", predictive=True)["run"]
    assert r["status"] == "success", r["error"]
    assert r["analysis"]["result"]["type"] == "clustering" and r["analysis"]["result"]["rows_used"] == 300
