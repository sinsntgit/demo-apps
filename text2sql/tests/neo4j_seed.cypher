// Test graph for tests/test_neo4j_live.py (run in Neo4j Browser on a THROWAWAY database)
CREATE (a:Person {name:'Ann',born:1980,salary:90000}),(b:Person {name:'Bob',born:1975,salary:70000}),(c:Person {name:'Cara',born:1990,salary:80000}),
(x:Company {name:'Acme',city:'Pune'}),(y:Company {name:'Globex',city:'Delhi'})
CREATE (a)-[:KNOWS {since:2015,how:'college'}]->(b),(b)-[:KNOWS {since:2018}]->(c),(a)-[:KNOWS {since:2020}]->(c),
(a)-[:WORKS_AT {since:2012,role:'CTO'}]->(x),(b)-[:WORKS_AT {since:2016}]->(x),(c)-[:WORKS_AT {since:2021}]->(y);
