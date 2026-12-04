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


# The bank graph for prediction, segments and anomalies

`bank_risk_graph.cypher` (written by `build_bank_graph.py`) creates an invented retail bank: 300 customers, about 400 accounts, about
5,000 transactions (Jan 2025 - Oct 2026), 40 merchants, devices and referrals. Run it once on an EMPTY practice database, connect it and
press Sync schema: the ten questions in `bank_risk_graph_questions.json` become verified examples and a chat with every question answered
is added a few seconds later. Ask the predictive ones yourself with *Use predictive capability* ticked.

- Forecast the monthly value of transactions for the next 6 months
- Which customers are likely to churn? Predict it from their profile and activity
- What drives customer churn?
- Predict how much each customer spends from their profile
- Segment our customers into 4 groups by spend, activity and tenure
- Which days had unusual transaction value?  (a festive-sale day and a fraud burst are built in)
- Which accounts behave unusually compared with the others?  (seven customers share one device)
- Show the customers who share a device
- Show who referred whom among the first 40 customers
- How much is spent in each merchant category?
