"""Cypher read-only guard (app/cypherguard.py). Pure Python; the live-server part runs only when
T2S_TEST_NEO4J is set to a bolt URI (see tests/test_neo4j_live.py)."""
import pytest

from app import cypherguard as cg

REFUSED = [
    "CREATE (n:Person {name:'x'}) RETURN n",
    "MATCH (n) SET n.x = 1 RETURN n",
    "MATCH (n) DETACH DELETE n",
    "MATCH (n) DELETE n",
    "MATCH (n) REMOVE n.x RETURN n",
    "MERGE (n:Person {name:'x'}) RETURN n",
    "MATCH (n) FOREACH (x IN [1] | SET n.a = x)",
    "LOAD CSV FROM 'file:///etc/passwd' AS r RETURN r",
    "USING PERIODIC COMMIT LOAD CSV FROM 'x' AS r RETURN r",
    "CREATE INDEX i FOR (n:Person) ON (n.name)",
    "DROP INDEX i",
    "CREATE CONSTRAINT c FOR (n:P) REQUIRE n.id IS UNIQUE",
    "CREATE DATABASE x",
    "DROP DATABASE neo4j",
    "GRANT ROLE admin TO bob",
    "ALTER USER neo4j SET PASSWORD 'x'",
    "SHOW USERS",
    "USE system MATCH (n) RETURN n",
    "MATCH (n) RETURN n; MATCH (m) RETURN m",
    "MATCH (n) RETURN n; DROP DATABASE neo4j",
    "CALL apoc.cypher.doIt('CREATE (n)', {}) YIELD value RETURN value",
    "CALL apoc.load.json('http://x') YIELD value RETURN value",
    "CALL dbms.security.createUser('a','b',false)",
    "CALL db.createLabel('Zed')",
    "CALL { CREATE (n:X) } RETURN 1",
    "CALL { MATCH (n) SET n.a = 1 } RETURN 1",
    "CALL { MATCH (n) DELETE n } IN TRANSACTIONS",
    "MATCH (n) RETURN apoc.text.join([n.a], ',')",
    "RETURN dbms.listConfig()",
    "MATCH (n) /* hidden */ SET n.a = 1",
    "MATCH (n)\n// comment\nDELETE n",
    "match (n) set n.a = 1",
    "PROFILE MATCH (n) RETURN n",
    "",
    "   ",
    "DROP CONSTRAINT c",
    "TERMINATE TRANSACTIONS 'x'",
    "MATCH (n) RETURN n /* unterminated",
    "MATCH (n {name: 'abc}) RETURN n",
]

ALLOWED = [
    "MATCH (n) RETURN n LIMIT 10",
    "MATCH (p:Person)-[r:ACTED_IN]->(m:Movie) RETURN p.name, type(r), m.title LIMIT 25",
    "MATCH (p:Person) WHERE p.name = 'Set Decorator' RETURN p",  # a refused word inside a text value
    "MATCH (p:Person) WHERE p.name = \"DROP TABLE\" RETURN p",
    "MATCH (n) RETURN n.set, n.start, n.delete LIMIT 5",  # property names that look like keywords
    "MATCH (n:`Create`) RETURN n LIMIT 5",  # quoted name
    "OPTIONAL MATCH (n:Person) RETURN count(n) AS c",
    "MATCH (n:Person) WITH n, count{ (n)-[:KNOWS]->() } AS k RETURN n.name, k ORDER BY k DESC SKIP 1 LIMIT 5",
    "UNWIND [1,2,3] AS x RETURN x",
    "RETURN 1",
    "MATCH (a)-[r]->(b) RETURN type(r), count(*) AS c ORDER BY c DESC",
    "MATCH p = shortestPath((a:Person {name:'A'})-[*..4]-(b:Person {name:'B'})) RETURN p",
    "CALL db.labels()",
    "CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType",
    "CALL db.schema.nodeTypeProperties()",
    "CALL { MATCH (n:Person) RETURN count(n) AS c } RETURN c",
    "MATCH (n) RETURN n.born AS born, duration.between(date('2020-01-01'), date()) AS d LIMIT 3",
    "MATCH (n) RETURN n LIMIT 3;",
    "```cypher\nMATCH (n) RETURN n LIMIT 3\n```",
    "MATCH (n) // trailing comment\nRETURN n LIMIT 2",
    "MATCH (n:Person) RETURN n UNION MATCH (m:Movie) RETURN m",
]


@pytest.mark.parametrize("q", REFUSED)
def test_refused(q):
    with pytest.raises(cg.CypherBlocked):
        cg.check(q)


@pytest.mark.parametrize("q", ALLOWED)
def test_allowed(q):
    assert cg.check(q).cypher


def test_extracts_labels_rels_properties():
    c = cg.check("MATCH (p:Person {born: 1960})-[r:ACTED_IN|DIRECTED]->(m:Movie) WHERE p.name = 'x' RETURN m.title")
    assert c.labels == ["Movie", "Person"]
    assert set(c.rel_types) >= {"ACTED_IN"}
    assert {"born", "name", "title"} <= set(c.properties)
