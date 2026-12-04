"""Neo4j checks against a real server. Skipped unless T2S_TEST_NEO4J is set to a bolt URI of a server that holds
the small test graph (Person/Company nodes, KNOWS/WORKS_AT relationships; see tests/neo4j_seed.cypher), e.g.
T2S_TEST_NEO4J=bolt://127.0.0.1:7687 python -m pytest tests/test_neo4j_live.py
Optional: T2S_TEST_NEO4J_USER / T2S_TEST_NEO4J_PASSWORD. Never put a real password in the repository."""
import os

import pytest

from tests.conftest import H
from tests.test_platform import ask

URI = os.environ.get("T2S_TEST_NEO4J")



@pytest.fixture(scope="module")
def neo(admin):
    if not URI:
        pytest.skip("T2S_TEST_NEO4J not set")
    client, _, model = admin
    cfg = {"uri": URI, "username": os.environ.get("T2S_TEST_NEO4J_USER", ""), "password": os.environ.get("T2S_TEST_NEO4J_PASSWORD", "")}
    conn = client.post("/api/connections", headers=H, json={
        "name": "Test graph", "db_type": "neo4j", "masked_columns": ["salary"], "config": cfg}).json()
    assert conn["db_type"] == "neo4j", conn
    return client, conn["id"], model


def test_connect_sync_schema(neo):
    client, conn, _ = neo
    t = client.post(f"/api/connections/{conn}/test", headers=H).json()
    assert t["ok"], t
    assert client.post(f"/api/connections/{conn}/sync", headers=H).json()["tables"] >= 4
    tables = {x["name"]: x for x in client.get(f"/api/connections/{conn}/schema").json()["tables"]}
    assert tables["Person"]["type"] == "node" and "(:Person {" in tables["Person"]["ddl"]
    assert tables["KNOWS"]["type"] == "relationship" and "since" in tables["KNOWS"]["ddl"]
    assert "(:Person)-[:KNOWS]->(:Person)" in tables["KNOWS"]["comment"]


def test_question_to_cypher_table_and_graph(neo, fake_llm):
    client, conn, model = neo
    client.post(f"/api/connections/{conn}/sync", headers=H)
    run = ask(client, conn, model, "people at companies")["run"]
    assert run["status"] == "success" and run["row_count"] == 3
    assert [c["name"] for c in run["columns"]] == ["person", "company", "since"]
    assert "MATCH" in run["final_sql"]
    g = ask(client, conn, model, "who knows whom")["run"]
    assert g["status"] == "success" and g["row_count"] == 3
    assert g["graph"]["nodes"] and {r["type"] for r in g["graph"]["rels"]} == {"KNOWS"}
    assert any(r["props"].get("since") == 2015 for r in g["graph"]["rels"])


def test_model_never_sees_results(neo, fake_llm):
    client, conn, model = neo
    fake_llm.REQUESTS.clear()
    ask(client, conn, model, "people at companies")
    sent = str(fake_llm.REQUESTS)
    assert "Acme" not in sent and "Cara" not in sent       # values live in the graph, not in the prompt
    assert "(:Person" in sent and "KNOWS" in sent          # the schema is


def test_writes_are_refused_and_nothing_changes(neo, fake_llm):
    client, conn, model = neo
    for q in ("delete everything", "create a person", "load file"):
        run = ask(client, conn, model, q)["run"]
        assert run["status"] == "blocked", (q, run)
    run = ask(client, conn, model, "how many people")["run"]
    assert run["rows"][0][0] == 3                              # still 3


def test_typed_cypher_is_guarded(neo):
    client, conn, _ = neo
    r = client.post(f"/api/connections/{conn}/cypher", headers=H, json={"cypher": "MATCH (p:Person) RETURN p.name AS n ORDER BY n"})
    assert r.status_code == 200 and [x[0] for x in r.json()["rows"]] == ["Ann", "Bob", "Cara"]
    for bad in ("MATCH (n) SET n.x = 1", "CALL apoc.help('x')", "MATCH (n) RETURN n; MATCH (m) RETURN m"):
        assert client.post(f"/api/connections/{conn}/cypher", headers=H, json={"cypher": bad}).status_code == 400


def test_masked_property_hidden(neo, fake_llm):
    client, conn, _ = neo
    r = client.post(f"/api/connections/{conn}/cypher", headers=H, json={"cypher": "MATCH (p:Person {name:'Ann'}) RETURN p"}).json()
    assert "90000" not in str(r) and "••••••" in str(r)
    assert client.post(f"/api/connections/{conn}/cypher", headers=H, json={"cypher": "MATCH (p:Person) RETURN p.salary"}).status_code == 400


def test_expand_details_between(neo):
    client, conn, _ = neo
    r = client.post(f"/api/connections/{conn}/cypher", headers=H, json={"cypher": "MATCH (p:Person {name:'Ann'}) RETURN p"}).json()
    ann = r["graph"]["nodes"][0]["id"]
    ex = client.post(f"/api/connections/{conn}/graph/expand", headers=H, json={"ids": [ann]}).json()
    assert {n["props"].get("name") for n in ex["nodes"]} >= {"Ann", "Bob", "Cara", "Acme"}
    assert {x["type"] for x in ex["rels"]} == {"KNOWS", "WORKS_AT"}
    det = client.post(f"/api/connections/{conn}/graph/details", headers=H, json={"ids": [ann]}).json()
    node = det["nodes"][0]
    assert node["props"]["salary"] == "••••••" and node["props"]["born"] == 1980
    assert {d["type"]: d["out"] for d in node["degree"]} == {"KNOWS": 2, "WORKS_AT": 1}
    ids = [n["id"] for n in ex["nodes"]]
    bt = client.post(f"/api/connections/{conn}/graph/between", headers=H, json={"ids": ids}).json()
    assert len(bt["rels"]) == 5          # Ann, Bob, Cara, Acme: 3 KNOWS + 2 WORKS_AT
    assert client.post(f"/api/connections/{conn}/graph/expand", headers=H, json={"ids": []}).json()["nodes"] == []


def test_typed_cypher_in_the_ask_box(neo, fake_llm):
    client, conn, model = neo
    fake_llm.REQUESTS.clear()
    run = ask(client, conn, model, "MATCH (p:Person)-[r:WORKS_AT]->(c:Company) RETURN p.name AS person, c.name AS company ORDER BY person")["run"]
    assert run["status"] == "success" and run["row_count"] == 3 and run["language"] == "Cypher"
    assert run["answer_source"]["kind"] == "typed" and not fake_llm.REQUESTS        # no AI model was used
    bad = ask(client, conn, model, "MATCH (n) SET n.x = 1 RETURN n")["run"]
    assert bad["status"] == "blocked" and "SET" in bad["error"]


def test_graph_summary_is_computed_locally(neo, fake_llm):
    client, conn, model = neo
    run = ask(client, conn, model, "who knows whom")["run"]
    assert run["summary"]["headline"].startswith("The answer holds 3 nodes and 3 relationships")
    assert any("Most connected" in b for b in run["summary"]["bullets"])
    assert "props" not in str(run["summary"])               # no node data in the summary text


# ---- the bundled company graph (sample_data/neo4j): only when a server holds it, T2S_TEST_NEO4J_COMPANY=1 ------------------
COMPANY = os.environ.get("T2S_TEST_NEO4J_COMPANY")


@pytest.mark.skipif(not COMPANY, reason="T2S_TEST_NEO4J_COMPANY not set (load sample_data/neo4j/company_graph.cypher first)")
def test_company_graph_sample_questions(admin, fake_llm):
    import json
    from app import config
    client, _, model = admin
    cfg = {"uri": URI, "username": os.environ.get("T2S_TEST_NEO4J_USER", ""), "password": os.environ.get("T2S_TEST_NEO4J_PASSWORD", "")}
    conn = client.post("/api/connections", headers=H, json={"name": "Company graph", "db_type": "neo4j", "config": cfg}).json()["id"]
    assert client.get(f"/api/connections/{conn}/sample-questions").json()["questions"] == []      # nothing synced yet
    assert client.post(f"/api/connections/{conn}/sync", headers=H).json()["tables"] >= 10
    spec = json.loads((config.BASE_DIR / "sample_data" / "neo4j" / "company_graph_questions.json").read_text(encoding="utf-8"))
    offered = client.get(f"/api/connections/{conn}/sample-questions").json()["questions"]
    assert offered == [q["question"] for q in spec["questions"]][:10]
    for q in spec["questions"]:
        run = ask(client, conn, model, q["question"])["run"]
        assert run["status"] == "success" and run["row_count"] > 0, (q["question"], run["error"])
        assert bool(run["graph"] and run["graph"]["rels"]) == (q["shows"] == "graph"), q["question"]
    run = ask(client, conn, model, "How many people work in each department?")["run"]
    assert dict(map(tuple, run["rows"])) == {"Engineering": 5, "Sales": 3, "Operations": 2}


def test_company_questions_file_is_valid_read_only_cypher():
    """Always runs: every sample Cypher passes the read-only guard and the questions are unique."""
    import json
    from app import config, cypherguard
    spec = json.loads((config.BASE_DIR / "sample_data" / "neo4j" / "company_graph_questions.json").read_text(encoding="utf-8"))
    assert len({q["question"] for q in spec["questions"]}) == len(spec["questions"]) >= 8
    for q in spec["questions"]:
        assert cypherguard.check(q["cypher"]).cypher and q["shows"] in ("graph", "table", "chart")
