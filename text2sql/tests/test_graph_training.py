"""Training on a graph data model: the Relationships tab gets the model of the graph (labels, relationship types and their properties),
measures are Cypher expressions over Label.property (checked, tried, suggested), the Bank risk demo ships its documentation notes,
and History can be filtered by date, data source and person. The checks on text always run; the ones on a real graph need the bank
server (see test_graph_demo)."""
import datetime as dt
import json
import time
from types import SimpleNamespace

import pytest

from app import config, measures
from tests.conftest import H
from tests.test_graph_demo import SPEC, bank  # noqa: F401  (the live fixture)

SCHEMA = {"tables": [
    {"name": "Customer", "type": "node", "comment": "", "columns": [{"name": "name", "type": "String"}, {"name": "income", "type": "Long"}]},
    {"name": "Transaction", "type": "node", "comment": "", "columns": [{"name": "amount", "type": "Long"}, {"name": "status", "type": "String"}, {"name": "date", "type": "Date"}]},
    {"name": "Account", "type": "node", "comment": "", "columns": [{"name": "balance", "type": "Long"}]},
    {"name": "MADE", "type": "relationship", "comment": "Relationship type (:Account)-[:MADE]->(:Transaction)", "columns": [{"name": "via", "type": "String"}]}],
    "graph": {"labels": [], "relationship_types": [{"type": "MADE", "joins": [{"from": "Account", "to": "Transaction"}], "properties": [], "count": 1}]}}
CONN = SimpleNamespace(db_type="neo4j", schema_json=SCHEMA)


def test_a_cypher_measure_is_checked_against_the_graph():
    ok = measures.check_expression(CONN, "sum(CASE WHEN Transaction.status = 'Settled' THEN Transaction.amount ELSE 0 END)")
    assert ok["ok"] and ok["fields"] == ["Transaction.status", "Transaction.amount"] and ok["tables"] == ["Transaction"] and not ok["warnings"]
    assert measures.check_expression(CONN, "count(Transaction)")["tables"] == ["Transaction"]
    assert measures.check_expression(CONN, "date.truncate('month', Transaction.date)")["fields"] == ["Transaction.date"]     # a namespaced function is not a label
    nope = measures.check_expression(CONN, "sum(Transaction.nope)")
    assert not nope["ok"] and "not a property of Transaction" in nope["problems"][0]
    assert "no node label or relationship type Ghost" in measures.check_expression(CONN, "sum(Ghost.x)")["problems"][0]
    assert "with its label" in measures.check_expression(CONN, "sum(t.amount)")["problems"][0]
    assert "whole query" in measures.check_expression(CONN, "sum(Transaction.amount) RETURN 1")["problems"][0]
    assert "no total" in measures.check_expression(CONN, "Transaction.amount * 2")["warnings"][0]
    assert not measures.check_expression(CONN, "apoc.cypher.run('x', {})")["ok"]                  # the read-only guard still decides
    assert not measures.check_expression(CONN, "sum(Transaction.amount); MATCH (n) DELETE n")["ok"]
    assert not measures.check_expression(CONN, "SELECT SUM(amount) FROM transactions")["ok"]      # SQL is not Cypher


def test_a_cypher_measure_gets_the_pattern_it_needs_to_be_tried():
    one = measures.check_expression(CONN, "sum(Transaction.amount)")
    assert measures.trial_sql(None, CONN, one) == "MATCH (a:`Transaction`) RETURN sum(a.amount) AS value"
    two = measures.check_expression(CONN, "sum(Transaction.amount) / count(Account)")
    assert measures.trial_sql(None, CONN, two) == "MATCH (a:`Account`)-[:`MADE`]->(b:`Transaction`) RETURN sum(b.amount) / count(a) AS value"
    rel = measures.check_expression(CONN, "count(MADE.via)")
    assert measures.trial_sql(None, CONN, rel) == "MATCH ()-[a:`MADE`]->() RETURN count(a.via) AS value"
    three = measures.check_expression(CONN, "sum(Transaction.amount) + sum(Customer.income) + sum(Account.balance)")
    assert measures.trial_sql(None, CONN, three) is None
    from app import cypherguard
    for q in (one, two, rel):
        assert cypherguard.check(measures.trial_sql(None, CONN, q))                                 # every trial query passes the guard


def test_the_builder_and_the_suggestion_prompt_speak_cypher_for_a_graph():
    b = measures.builder(CONN)
    assert b["language"] == "Cypher" and {t["name"] for t in b["tables"]} == {"Customer", "Transaction", "Account", "MADE"}
    assert any(f["insert"].startswith("sum(") for f in b["functions"]) and not any("NULLIF" in f["insert"] and "Safe" not in f["name"] for f in b["functions"])
    system = measures.SUGGEST_SYSTEM_CYPHER.format(industry="Banking", limit=5, aggregations="a", units="b")
    user = "\n".join(measures._graph_schema_lines(CONN))
    assert "Cypher, not SQL" in system and "Label.property" in system
    assert "(:Transaction) properties: amount Long, status String, date Date" in user and "[:MADE] (:Account)-[:MADE]->(:Transaction)" in user


def test_the_bank_documentation_describes_the_graph_it_ships_with():
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    docs = spec["documentation"]
    assert len(docs) >= 5 and len({d["title"] for d in docs}) == len(docs) and all(len(d["content"]) > 200 for d in docs)
    text = "\n".join(d["content"] for d in docs)
    for label in spec["needs_labels"]:
        assert label in text
    for rel in ("OWNS", "MADE", "AT", "USES", "REFERRED"):
        assert f"[:{rel}]" in text


# ---- live: the bank graph -------------------------------------------------------------------------------------------------------
def test_syncing_adds_the_documentation_notes(bank):
    c, conn = bank["c"], bank["conn"]
    spec = json.loads(SPEC.read_text(encoding="utf-8"))
    for _ in range(120):                                                                    # prepared in the background after the sync
        r = c.get(f"/api/training/{conn}")
        data = r.json()
        docs = [i for i in (data if isinstance(data, list) else data.get("items", data.get("training", []))) if i.get("kind") == "documentation"]
        if len(docs) >= len(spec["documentation"]):
            break
        time.sleep(0.5)
    assert {d["title"] for d in docs} >= {d["title"] for d in spec["documentation"]}, [d["title"] for d in docs]
    assert all(d.get("status", "approved") == "approved" for d in docs)


def test_the_relationships_tab_gets_the_graph_model(bank):
    c, conn = bank["c"], bank["conn"]
    g = c.get(f"/api/graph/{conn}").json()
    model = g["graph_model"]
    assert g["connection"]["db_type"] == "neo4j"
    assert {l["label"] for l in model["labels"]} >= {"Customer", "Account", "Transaction", "Merchant", "Device"}
    rels = {r["type"]: r for r in model["relationship_types"]}
    assert set(rels) >= {"OWNS", "MADE", "AT", "USES", "REFERRED"}
    assert {"from": "Account", "to": "Transaction"} in rels["MADE"]["joins"] and {"from": "Customer", "to": "Customer"} in rels["REFERRED"]["joins"]
    assert all(r["count"] for r in rels.values() if r["type"] in ("OWNS", "MADE"))


def test_measures_on_the_graph_are_cypher_and_can_be_tried_and_suggested(bank, fake_llm):
    c, conn, model = bank["c"], bank["conn"], bank["model"]
    b = c.get(f"/api/measures/{conn}/builder").json()
    assert b["language"] == "Cypher" and any(t["name"] == "Transaction" and any(x["name"] == "amount" for x in t["columns"]) for t in b["tables"])
    assert c.get(f"/api/measures/{conn}").json()["language"] == "Cypher"
    r = c.post(f"/api/measures/{conn}/check-expression", headers=H, json={"expression": "sum(Transaction.amount)", "run": True}).json()
    assert r["ok"] and r["trial"]["value"] > 0 and r["trial"]["sql"].startswith("MATCH (a:`Transaction`)"), r
    two = c.post(f"/api/measures/{conn}/check-expression", headers=H,
                 json={"expression": "sum(Transaction.amount) / count(Account)", "run": True}).json()
    assert two["ok"] and two["trial"]["value"] > 0, two
    before = len(fake_llm.REQUESTS)
    out = c.post(f"/api/measures/{conn}/suggest", headers=H, json={"industry": "Banking and lending", "model_id": model}).json()
    sent = str(fake_llm.REQUESTS[before:])
    assert "Cypher, not SQL" in sent and "(:Transaction) properties:" in sent
    by = {m["key"]: m for m in out["measures"]}
    assert by["settled_value"]["check"]["ok"] and by["settled_value"]["source_fields"] == ["Transaction.status", "Transaction.amount"]
    assert by["average_ticket"]["check"]["ok"]
    assert not by["sql_style"]["check"]["ok"] and not by["bad_property"]["check"]["ok"] and "nope" in by["bad_property"]["check"]["problems"][0]
    keep = {k: by["settled_value"][k] for k in ("key", "name", "formula", "sql_expression", "aggregation", "unit", "source_fields", "assumptions")}
    saved = c.post(f"/api/measures/{conn}", headers=H, json=keep).json()
    c.post(f"/api/measures/item/{saved['id']}/approve", headers=H, json={})
    from app.db import SessionLocal
    with SessionLocal() as db:
        text = measures.prompt_section(db, conn)
    assert "Cypher: sum(CASE WHEN Transaction.status" in text and "Label.property" in text
    c.post(f"/api/measures/item/{saved['id']}/retire", headers=H, json={})


def test_history_is_filtered_by_date_data_source_and_person(admin):
    c, _, model = admin
    me = c.get("/api/auth/me").json()
    everything = c.get("/api/chat/history").json()
    assert everything
    today = dt.date.today().isoformat()
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    assert len(c.get(f"/api/chat/history?date_from={today}&date_to={tomorrow}").json()) == len(everything)
    assert c.get(f"/api/chat/history?date_to=2000-01-01").json() == []                       # nothing that old
    assert c.get(f"/api/chat/history?date_from={tomorrow}").json() == []
    one = everything[0]
    names = {r["connection_name"] for r in everything}
    conn_id = next(x["id"] for x in c.get("/api/connections").json() if x["name"] == one["connection_name"])
    only = c.get(f"/api/chat/history?connection_id={conn_id}").json()
    assert only and {r["connection_name"] for r in only} == {one["connection_name"]} and len(only) <= len(everything)
    assert len(names) < 2 or len(only) < len(everything)
    assert len(c.get(f"/api/chat/history?user_id={me['id']}").json()) == len(everything)
    assert c.get(f"/api/chat/history?user_id={me['id'] + 999}").json() == []                 # never somebody else's questions
    assert c.get("/api/chat/history?date_from=yesterday").status_code == 400
