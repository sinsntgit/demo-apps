# Questions to try on the company graph

Add the graph with `company_graph.cypher`, connect it in AskData (Data models → Connect a data source → Neo4j (graph)),
press Sync schema. The Ask page then offers these as “Try one of these” buttons (also listed with their Cypher in `company_graph_questions.json`):

- Show how the people in Engineering report to each other
- Who works on the Atlas Platform project, and for how many hours a week?
- Which clients does each project serve, and what is each contract worth?
- Who manages the most client accounts?
- Show Meera Iyer and everything she is connected to
- Which departments have the biggest budget?
- How many people work in each department?
- Who mentors whom?

You can also type Cypher straight into the Ask box, for example:

    MATCH (p:Person)-[r:WORKS_IN]->(d:Department) RETURN p, r, d

Add `salary` to the data model's "Masked columns" to hide it everywhere (graph, table, answers).
