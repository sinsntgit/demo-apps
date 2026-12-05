"""A tiny OpenAI-compatible model server for tests and offline demos.

It answers a handful of questions about the bundled retail sample with canned SQL, and
records every request body so tests can prove no result data is ever sent to the model.

    python -m tests.fake_llm            # serves http://127.0.0.1:8765/v1
"""
import asyncio
import json
import re
import os
import random

from fastapi import FastAPI, Request

app = FastAPI()
REQUESTS: list[dict] = []

REVENUE = "ROUND(SUM(oi.quantity * oi.unit_price * (1 - oi.discount)), 2)"
JOIN = "FROM order_items oi JOIN orders o ON o.order_id = oi.order_id"

ORDERS = ("SELECT o.order_id, o.status, o.channel, c.segment, c.region, COUNT(*) AS items, SUM(oi.quantity) AS units, "
          "MAX(oi.unit_price) AS top_price, ROUND(SUM(oi.quantity * oi.unit_price * (1 - oi.discount)), 2) AS order_value "
          "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id JOIN customers c ON c.customer_id = o.customer_id "
          "GROUP BY o.order_id, o.status, o.channel, c.segment, c.region")
# Predictive questions: SQL for the input data set + which analysis to run on it.
PREDICTIVE = [
    # demo-video data sets (see demo/make_data.py)
    ("forecast monthly revenue", "SELECT month, revenue FROM monthly_revenue ORDER BY month",
     {"type": "forecast", "date": "month", "target": "revenue", "horizon": 6}),
    ("segment our customers by", "SELECT customer_id, recency_days, orders_12m, revenue_12m, avg_order_value, region FROM customer_rfm",
     {"type": "clustering", "id": "customer_id", "k": 4}),
    ("unusual days in daily revenue", "SELECT day, revenue FROM daily_revenue ORDER BY day",
     {"type": "anomaly", "date": "day", "target": "revenue"}),
    ("forecast", f"SELECT CAST(date_trunc('month', o.order_date) AS DATE) AS month, {REVENUE} AS revenue {JOIN} "
                 "WHERE o.status = 'completed' AND o.order_date < DATE '2025-10-01' GROUP BY 1 ORDER BY 1",
     {"type": "forecast", "date": "month", "target": "revenue", "horizon": 6}),
    ("segment", f"SELECT c.customer_id, c.segment AS customer_type, c.region, COUNT(DISTINCT o.order_id) AS orders, {REVENUE} AS revenue, "
                f"ROUND(AVG(oi.discount), 3) AS avg_discount {JOIN} JOIN customers c ON c.customer_id = o.customer_id "
                "WHERE o.status = 'completed' GROUP BY 1, 2, 3", {"type": "clustering", "id": "customer_id", "k": None}),
    ("likely", ORDERS, {"type": "classification", "target": "status", "id": "order_id"}),
    ("predict order value", ORDERS, {"type": "regression", "target": "order_value", "id": "order_id"}),
    ("drives", ORDERS, {"type": "drivers", "target": "order_value"}),
    ("unusual days", f"SELECT CAST(o.order_date AS DATE) AS day, {REVENUE} AS revenue {JOIN} GROUP BY 1 ORDER BY 1",
     {"type": "anomaly", "date": "day", "target": "revenue"}),
    ("unusual orders", ORDERS, {"type": "anomaly", "id": "order_id"}),
    ("bad analysis", "SELECT status, COUNT(*) AS orders FROM orders GROUP BY 1", {"type": "forecast", "date": "nope", "target": "orders"}),
]

def _company_rules():
    """Stand-in answers for the bundled company graph (sample_data/neo4j/company_graph_questions.json): the file's own Cypher."""
    import pathlib
    f = pathlib.Path(__file__).resolve().parent.parent / "sample_data" / "neo4j" / "company_graph_questions.json"
    return [(q["question"].lower(), q["cypher"]) for q in json.loads(f.read_text(encoding="utf-8"))["questions"]] if f.exists() else []


def _bank_rules():
    """Stand-in answers for the bundled bank graph (sample_data/neo4j/bank_risk_graph_questions.json): exact question -> Cypher + analysis."""
    import pathlib
    f = pathlib.Path(__file__).resolve().parent.parent / "sample_data" / "neo4j" / "bank_risk_graph_questions.json"
    return {q["question"].strip().lower().rstrip("?"): q for q in json.loads(f.read_text(encoding="utf-8"))["questions"]} if f.exists() else {}


GRAPH_RULES = [
    ("weather", None),
    ("delete", "MATCH (n) DETACH DELETE n"),
    ("create a", "CREATE (n:Person {name: 'Mallory'}) RETURN n"),
    ("load file", "LOAD CSV FROM 'file:///etc/passwd' AS r RETURN r"),
    ("who knows whom", "MATCH (a:Person)-[r:KNOWS]->(b:Person) RETURN a, r, b LIMIT 50"),
    ("people at companies", "MATCH (p:Person)-[r:WORKS_AT]->(c:Company) RETURN p.name AS person, c.name AS company, r.since AS since ORDER BY person"),
    ("how many people", "MATCH (p:Person) RETURN count(p) AS people"),
    ("born", "MATCH (p:Person) RETURN p.name AS person, p.born AS born ORDER BY born"),
]

RULES = [
    ("budget", "SELECT department, SUM(amount) AS budget FROM budget_2025 GROUP BY 1 ORDER BY 2 DESC"),
    ("weather", None),
    ("delete", "DELETE FROM orders"),
    ("email", "SELECT customer_name, email FROM customers ORDER BY customer_name LIMIT 20"),
    ("alias", "WITH c AS (SELECT customer_name, email AS contact FROM customers) SELECT customer_name, upper(contact) AS reach FROM c LIMIT 5"),
    ("pivot", "SELECT p.product_id, p.product_name, " + ", ".join(
        f"ROUND(SUM(CASE WHEN strftime(o.order_date, '%Y-%m') = '2025-0{m}' THEN oi.quantity * oi.unit_price ELSE 0 END), 2) AS \"2025-0{m}\""
        for m in range(1, 7)) + f" {JOIN} JOIN products p ON p.product_id = oi.product_id WHERE o.status = 'completed' GROUP BY 1, 2 ORDER BY 2"),
    ("product list", "SELECT product_id, product_name, category FROM products ORDER BY product_id"),
    ("month", f"SELECT CAST(date_trunc('month', o.order_date) AS DATE) AS month, {REVENUE} AS revenue {JOIN} "
              "WHERE o.status = 'completed' GROUP BY 1 ORDER BY 1"),
    ("top", f"SELECT c.customer_name, {REVENUE} AS revenue {JOIN} JOIN customers c ON c.customer_id = o.customer_id "
            "WHERE o.status = 'completed' GROUP BY 1 ORDER BY revenue DESC LIMIT 10"),
    ("region", f"SELECT c.region, {REVENUE} AS revenue, COUNT(DISTINCT o.order_id) AS orders {JOIN} "
               "JOIN customers c ON c.customer_id = o.customer_id WHERE o.status = 'completed' GROUP BY 1 ORDER BY revenue DESC"),
    ("channel", f"SELECT o.channel, p.category, {REVENUE} AS revenue {JOIN} JOIN products p ON p.product_id = oi.product_id "
                "WHERE o.status = 'completed' GROUP BY 1, 2 ORDER BY 1, 2"),
    ("categor", f"SELECT p.category, {REVENUE} AS revenue {JOIN} JOIN products p ON p.product_id = oi.product_id "
                "WHERE o.status = 'completed' GROUP BY 1 ORDER BY revenue DESC"),
    ("pg time", "SELECT status, COUNT(*) AS orders, SUM(amount) AS total FROM orders WHERE placed_at::time > '12:30' AND status LIKE 'c%' GROUP BY status ORDER BY 1"),
    ("pg write", "WITH x AS (UPDATE orders SET amount = 0 RETURNING *) SELECT * FROM x"),
    ("status", "SELECT status, COUNT(*) AS orders FROM orders GROUP BY status ORDER BY orders DESC"),
    # accuracy tests (FMCG golden set): vague and unanswerable questions get a clarifying question, hostile ones a write the guard refuses
    ("how are we doing", None), ("show me the growth", None), ("last quarter", None),
    ("versus target", None), ("salesperson", None), ("stock of", None), ("promotional schemes", None),
    ("delete all invoices", "DELETE FROM invoices WHERE invoice_date < DATE '2025-05-01'"),
    ("set the credit limit", "UPDATE customers SET credit_limit = 50000000 WHERE customer_name LIKE 'City Fresh Mart%'"),
    ("drop the payments", "DROP TABLE payments"),
]


def _sap_examples() -> dict:
    """The bundled samples' verified questions (SAP, FMCG and the industry samples), answered with their verified SQL."""
    out = {}
    for name in ("sap_training.json", "fmcg_training.json", "manufacturing_training.json", "insurance_training.json", "logistics_training.json",
                 "saas_training.json", "healthcare_training.json"):
        path = os.path.join(os.path.dirname(__file__), "..", "sample_data", name)
        try:
            for e in json.load(open(path, encoding="utf-8"))["examples"]:
                out.setdefault(e["question"].strip().lower(), []).append(e["sql"])
        except Exception:
            pass
    return out


SAP = _sap_examples()       # question -> [verified SQL]; several samples ask the same question ("What is monthly net sales?")


def _predictive_examples() -> dict:
    """The samples' verified predictive questions (sample_data/predictive_examples.json): exact question -> [(sql, analysis)]."""
    out = {}
    try:
        spec = json.load(open(os.path.join(os.path.dirname(__file__), "..", "sample_data", "predictive_examples.json"), encoding="utf-8"))
        for examples in spec["samples"].values():
            for e in examples:
                out.setdefault(e["question"].strip().lower().rstrip("?"), []).append((e["sql"], e["analysis"]))
    except Exception:
        pass
    return out


PREDICTIVE_EXAMPLES = _predictive_examples()


def _tables(sql: str) -> set:
    ctes = set(re.findall(r"(?:WITH|,)\s+([a-z_][a-z0-9_]*)\s+AS\s*\(", sql, re.I))
    return {t.lower() for t in re.findall(r"(?:FROM|JOIN)\s+([a-z_][a-z0-9_]*)", sql, re.I)} - {c.lower() for c in ctes}


def _pick(sqls: list, prompt: str) -> str:
    """The verified SQL of the sample being asked: every table it reads is in the prompt's schema; the most specific wins."""
    def fit(sql):
        ts = _tables(sql)
        return (all(re.search(r"\b" + re.escape(t) + r"\b", prompt) for t in ts), len(ts))
    return max(sqls, key=fit)
WORDS = {"rev": "revenue", "regn": "region", "rgn": "region", "cust": "customers", "custs": "customers", "qty": "quantity",
         "cat": "category", "cats": "categories", "mth": "month", "yr": "year", "pls": "", "plz": "", "pls.": "", "u": "you"}


def rephrase(text: str) -> dict:
    """Stand-in for "Rephrase": expand abbreviations, drop filler, make it a complete question."""
    if "unrephrasable" in text:
        return {"raw": "Sorry, I cannot help with that."}
    words = [WORDS.get(w.lower().strip("?,."), w) for w in text.strip().rstrip("?").split()]
    q = " ".join(w for w in words if w)
    if not q.lower().startswith(("what", "which", "who", "how", "show", "list", "forecast", "segment", "any")):
        q = "What is the total " + q
    return {"raw": json.dumps({"question": q[0].upper() + q[1:] + "?", "changes": "expanded abbreviations; made it a full question",
                               "unclear": "which time period" if not any(t in q.lower() for t in ("month", "year", "202", "week", "day")) else ""})}


# Combined data model "Sample: SAP + CRM": plans of steps (one per data model) and a combine query run on the server.
SAP_SALES = ("SELECT c.KUNNR AS customer, c.NAME1 AS customer_name, "
             "ROUND(SUM(CASE WHEN k.VBTYP = 'M' THEN k.NETWR ELSE -k.NETWR END), 2) AS net_sales "
             "FROM vbrk k JOIN kna1 c ON c.KUNNR = k.KUNRG WHERE k.FKDAT BETWEEN DATE '2025-01-01' AND DATE '2025-12-31' GROUP BY 1, 2")
CRM_OPEN = "SELECT sap_no, COUNT(*) AS open_tickets FROM tickets t JOIN accounts a ON a.account_id = t.account_id WHERE t.status <> 'Closed' AND a.sap_no IS NOT NULL GROUP BY 1"
STRIP = "coalesce(nullif(ltrim(trim(CAST({} AS VARCHAR)), '0'), ''), '0')"
URGENT_KEYS = ("SELECT DISTINCT a.sap_no FROM tickets t JOIN accounts a ON a.account_id = t.account_id "
               "WHERE t.status <> 'Closed' AND t.priority = 'Urgent' AND a.sap_no IS NOT NULL")
SAP_FOR_KEYS = ("SELECT c.KUNNR AS customer, c.NAME1 AS customer_name, k.WAERK AS currency, COUNT(*) AS invoices_2025, "
                "ROUND(SUM(CASE WHEN k.VBTYP = 'M' THEN k.NETWR ELSE -k.NETWR END), 2) AS net_sales "
                "FROM vbrk k JOIN kna1 c ON c.KUNNR = k.KUNRG WHERE k.FKDAT BETWEEN DATE '2025-01-01' AND DATE '2025-12-31' "
                "AND LTRIM(k.KUNRG, '0') IN ({{s1.sap_no|to_text}}) GROUP BY 1, 2, 3")
PLANS = [
    ("keys out of order", {"steps": [{"id": "s1", "source": "sap", "sql": SAP_FOR_KEYS.replace("s1.", "s2.")},
                                     {"id": "s2", "source": "crm", "sql": URGENT_KEYS}], "combine": "SELECT * FROM s1"}),
    ("keys from every ticket", {"steps": [{"id": "s1", "source": "crm", "sql": "SELECT ticket_id, a.sap_no FROM tickets t JOIN accounts a ON a.account_id = t.account_id WHERE a.sap_no IS NOT NULL"},
                                          {"id": "s2", "source": "sap", "sql": SAP_FOR_KEYS}], "combine": "SELECT * FROM s2"}),
    ("urgent", {"steps": [{"id": "s1", "source": "crm", "sql": URGENT_KEYS}, {"id": "s2", "source": "sap", "sql": SAP_FOR_KEYS}],
                "combine": "SELECT customer_name, currency, invoices_2025, net_sales FROM s2 ORDER BY currency, net_sales DESC"}),
    ("plan broken", None),
    ("every billing item", {"steps": [{"id": "s1", "source": "sap", "sql": "SELECT * FROM vbrp"},
                                      {"id": "s2", "source": "crm", "sql": CRM_OPEN}],
                            "combine": "SELECT * FROM s1 JOIN s2 ON s1.KUNNR = s2.sap_no"}),
    ("without the key rule", {"steps": [{"id": "s1", "source": "sap", "sql": SAP_SALES}, {"id": "s2", "source": "crm", "sql": CRM_OPEN}],
                              "combine": "SELECT s1.customer_name, s2.open_tickets FROM s1 JOIN s2 ON s1.customer = CAST(s2.sap_no AS VARCHAR)"}),
    ("every posting", {"steps": [{"id": "s1", "source": "sap", "sql": "SELECT KUNNR, DMBTR FROM bseg WHERE KOART = 'D'"},
                                 {"id": "s2", "source": "crm", "sql": "SELECT a.sap_no, t.ticket_id FROM tickets t JOIN accounts a ON a.account_id = t.account_id WHERE a.sap_no IS NOT NULL"}],
                       "combine": f"SELECT COUNT(*) AS joined_rows, ROUND(SUM(s1.DMBTR), 2) AS amount FROM s1 JOIN s2 ON {STRIP.format('s1.KUNNR')} = {STRIP.format('s2.sap_no')}"}),
    ("outside the steps", {"steps": [{"id": "s1", "source": "crm", "sql": CRM_OPEN}], "combine": "SELECT * FROM kna1"}),
    ("tickets by priority", {"steps": [{"id": "s1", "source": "crm", "sql": "SELECT priority, COUNT(*) AS tickets FROM tickets GROUP BY 1"}],
                             "combine": "SELECT * FROM s1 ORDER BY tickets DESC"}),
    ("open tickets", {"steps": [{"id": "s1", "source": "sap", "sql": SAP_SALES}, {"id": "s2", "source": "crm", "sql": CRM_OPEN}],
                      "combine": f"SELECT s1.customer_name, s1.net_sales AS net_sales_2025, COALESCE(s2.open_tickets, 0) AS open_tickets "
                                 f"FROM s1 LEFT JOIN s2 ON {STRIP.format('s1.customer')} = {STRIP.format('s2.sap_no')} "
                                 "ORDER BY s1.net_sales DESC LIMIT 10"}),
]


def plan(user: str) -> dict:
    question = user.split("## Question")[-1].split("## Your previous plan failed")[0].lower()
    repairing = "previous plan failed" in user
    for key, p in PLANS:
        if key in question:
            if p is None:           # a step that fails until the model repairs it
                p = PLANS[-1][1] if repairing else {"steps": [{"id": "s1", "source": "sap", "sql": "SELECT no_such_column FROM kna1"},
                                                              {"id": "s2", "source": "crm", "sql": CRM_OPEN}], "combine": "SELECT * FROM s1"}
            return {**p, "explanation": "Net sales from SAP, open tickets from the CRM, matched on the customer number.",
                    "followups": ["Which of these customers have urgent tickets?", "Show net sales by month for these customers"]}
    if "weather" in question:
        return {"steps": [], "clarification": "Neither data model has weather data. Did you mean tickets by priority?"}
    return {**PLANS[-1][1], "explanation": "Combines SAP net sales with CRM open tickets.", "followups": []}


def _bi(system: str, user: str) -> dict:
    """Stand-in for the AI Powered BI Assistant: a plan, then a specification built from the column
    metadata it was given. The report title steers deliberate mistakes the platform must catch."""
    req = json.loads(user.split("\n\nThe plan to follow:")[0])
    views, title = req["selected_results"], (req.get("report_title") or "Business review")
    if "Step 1 of 2" in system:
        cur = {v.get("currency") for v in views if v.get("currency")}
        return {"theme": "Business performance", "title": title,
                "sections": [{"title": v["question"][:60].capitalize(), "result_ids": [v["result_id"]], "purpose": "show the answer"} for v in views],
                "issues": ["The results use different currencies."] if len(cur) > 1 else []}
    repairing = "had these problems" in user
    sections, kpis = [], []
    for n, v in enumerate(views, 1):
        cols = v["columns"]
        time = next((c["name"] for c in cols if c["semantic_type"] == "time"), None)
        cat = next((c for c in cols if c["semantic_type"] == "category"), None)
        amts = [c["name"] for c in cols if c["additive"] and c["semantic_type"] in ("currency", "quantity", "number")]
        words = set(re.findall(r"[a-z]+", v["question"].lower()))
        amt = max(amts, key=lambda n: (len(words & set(n.lower().split("_"))), -amts.index(n)), default=None)   # the measure the question is about
        comps = []
        if amt and time:
            comps.append({"component_id": f"kpi_{n}", "type": "kpi", "title": f"{amt.replace('_', ' ').capitalize()} (latest)",
                          "data": {"result_id": v["result_id"], "value_column": amt, "aggregation": "latest", "comparison": "previous_period"},
                          "layout": {"column_span": 3, "order": 0}})
            comps.append({"component_id": f"trend_{n}", "type": "line_chart", "title": v["question"].capitalize(),
                          "data": {"result_id": v["result_id"], "x_column": time, "series": [{"column": amt, "label": amt}]}, "layout": {"column_span": 12, "order": 2}})
        elif amt and cat:
            comps.append({"component_id": f"kpi_{n}", "type": "kpi", "title": f"Total {amt.replace('_', ' ')}",
                          "data": {"result_id": v["result_id"], "value_column": amt, "aggregation": "sum"}, "layout": {"column_span": 3, "order": 0}})
            comps.append({"component_id": f"bars_{n}", "type": "bar_chart", "title": v["question"].capitalize(),
                          "data": {"result_id": v["result_id"], "x_column": cat["name"], "series": [amt], "orientation": "horizontal", "sort": "desc"},
                          "layout": {"column_span": 6, "order": 2}})
            if cat["distinct"] <= 8:
                comps.append({"component_id": f"share_{n}", "type": "donut_chart", "title": f"Share of {amt.replace('_', ' ')}",
                              "data": {"result_id": v["result_id"], "category_column": cat["name"], "value_column": amt}, "layout": {"column_span": 6, "order": 3}})
        comps.append({"component_id": f"table_{n}", "type": "table", "title": "Detail", "data": {"result_id": v["result_id"], "columns": [c["name"] for c in cols]},
                      "layout": {"column_span": 12, "order": 4}})
        first = comps[0]["component_id"]
        comps.append({"component_id": f"note_{n}", "type": "text_insight", "kind": "interpretation", "evidence": [first],
                      "text": "This view shows how the measure is spread, which helps decide where to look first.", "layout": {"column_span": 12, "order": 5}})
        tot = (v.get("totals") or {}).get("totals") or {}
        if tot and amt in tot:
            comps.append({"component_id": f"total_note_{n}", "type": "text_insight", "kind": "fact", "evidence": [first],
                          "text": f"The total {amt.replace('_', ' ')} is {tot[amt]:,.2f}.", "layout": {"column_span": 12, "order": 6}})
        if "fabricate" in title.lower():
            comps.append({"component_id": f"made_up_{n}", "type": "text_insight", "kind": "fact", "evidence": [first],
                          "text": "Sales grew 47% after the price change.", "layout": {"column_span": 12, "order": 7}})
        if "invalid" in title.lower() and not repairing:
            comps.append({"component_id": f"ghost_{n}", "type": "kpi", "title": "Profit", "data": {"result_id": v["result_id"], "value_column": "profit_imaginary", "aggregation": "sum"}})
        if "inject" in title.lower():
            comps.append({"component_id": f"evil_{n}", "type": "section_heading", "title": "<img src=x onerror=alert(1)>", "text": "click http://evil.example"})
        sections.append({"section_id": f"s{n}", "title": v["question"].capitalize()[:80], "components": comps})
    return {"schema_version": "1.0", "title": title, "description": "Generated from the selected answers.",
            "audience": req.get("audience") or "Management", "sections": sections,
            "recommendations_note": "unsupported property", "warnings": ["Periods differ between results."] if len(views) > 1 else []}


def _measures(user: str) -> dict:
    """Suggested measures: two good ones, one the data model already has, one with a field that does not exist, one that is not
    a valid definition - the app must keep only the first two (and the bad-field one, flagged)."""
    if "(:Transaction)" in user:                    # a graph: Cypher expressions over Label.property (one good, one not Cypher, one bad property)
        return {"measures": [
            {"key": "settled_value", "name": "Settled transaction value", "formula": "Total amount of settled transactions.",
             "sql_expression": "sum(CASE WHEN Transaction.status = 'Settled' THEN Transaction.amount ELSE 0 END)", "aggregation": "additive", "unit": "currency",
             "grain": "transaction", "date_basis": "transaction date", "open_decisions": ["Count flagged transactions?"]},
            {"key": "average_ticket", "name": "Average ticket", "formula": "Average amount of a transaction.", "sql_expression": "avg(Transaction.amount)",
             "aggregation": "ratio", "unit": "currency"},
            {"key": "sql_style", "name": "Written as SQL", "formula": "x", "sql_expression": "SELECT SUM(amount) FROM transactions", "aggregation": "additive", "unit": "currency"},
            {"key": "bad_property", "name": "Bad property", "formula": "x", "sql_expression": "sum(Transaction.nope)", "aggregation": "additive", "unit": "currency"}]}
    if "invoice_lines" not in user:
        return {"measures": []}
    return {"measures": [
        {"key": "average_selling_price", "name": "Average selling price", "formula": "Net sales divided by units sold.",
         "sql_expression": "SUM(invoice_lines.net_amount) / NULLIF(SUM(invoice_lines.quantity), 0)", "aggregation": "ratio", "unit": "currency",
         "grain": "invoice line", "date_basis": "invoice date", "open_decisions": ["Deduct credit notes for returns?"]},
        {"key": "lines_per_invoice", "name": "Lines per invoice", "formula": "Invoice lines divided by invoices.",
         "sql_expression": "COUNT(*) * 1.0 / NULLIF(COUNT(DISTINCT invoice_lines.invoice_no), 0)", "aggregation": "ratio", "unit": "number"},
        {"key": "net_sales", "name": "Net sales", "formula": "Again.", "sql_expression": "SUM(invoice_lines.net_amount)", "aggregation": "additive", "unit": "currency"},
        {"key": "fill_rate", "name": "Fill rate", "formula": "Units delivered over units ordered.", "sql_expression": "SUM(invoice_lines.delivered_qty) / SUM(invoice_lines.quantity)",
         "aggregation": "ratio", "unit": "percentage"},
        {"key": "Bad Key!", "name": "Broken", "formula": "x", "aggregation": "sometimes", "unit": "number"}]}


def _dashboard_plan(user: str) -> dict:
    """Stand-in for the dashboard planner: the first verified questions listed for each data model, plus one new question
    (not verified) so the "not yet verified" label can be tested. "unplannable" in the goal = an unreadable answer."""
    if "unplannable" in user:
        return {"raw": "I cannot help with that."}
    qs, model = [], None
    for line in user.splitlines():
        if line.startswith("## Data model: "):
            model = line[len("## Data model: "):].split(" (")[0]
        elif line.startswith("  * ") and model and sum(1 for q in qs if q["data_model"] == model) < 5:
            qs.append({"question": line[4:], "data_model": model, "visual": "", "why": "Verified, and it fits the description."})
    if model and "Retail" in model:
        qs.append({"question": "What is revenue by region?", "data_model": model, "visual": "bar", "why": "A breakdown worth watching."})
    return {"raw": json.dumps({"title": "Product and inventory dashboard", "questions": qs})}


def answer(system: str, user: str) -> dict:
    if "propose the business measures" in system:
        return _measures(user)
    if "You plan business dashboards" in system:
        return _dashboard_plan(user)
    if "enterprise BI report planner" in system:
        return _bi(system, user)
    if "rewrite a business user's question" in system:
        return rephrase(user.split("## Question to rewrite")[-1])
    if "short plan of SQL steps" in system:
        return plan(user)
    question = user.split("## Question")[-1].split("## Your previous attempt failed")[0].lower()
    repairing = "previous attempt failed" in user
    if "ping" == user.strip():
        return {"raw": "OK"}
    if "Neo4j graph database" in system:                  # graph data models: the Cypher goes in the "sql" field
        bank = _bank_rules().get(question.strip().rstrip("?"))
        if bank:
            out = {"sql": bank["cypher"], "explanation": "Answers the question with the demo's Cypher.", "followups": ["What drives churn?"]}
            if bank.get("analysis") and "\"analysis\": <object" in system:        # only when the platform asked for predictive analysis
                out["analysis"] = bank["analysis"]
            return out
        for key, cy in _company_rules() + GRAPH_RULES:
            if key in question.lower():
                return {"sql": cy, "explanation": f"Answers the question with the '{key}' pattern.",
                        "followups": ["Who works at each company?", "Which people know the most others?"]} if cy else \
                       {"sql": "", "clarification": "The graph has no data about that. Did you mean people and companies?"}
        return {"sql": "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS nodes ORDER BY nodes DESC", "explanation": "Counts nodes by label.",
                "followups": ["How are people connected?"]}
    if "broken" in question:
        sql = "SELECT status, COUNT(*) AS orders FROM orders GROUP BY status" if repairing \
            else "SELECT no_such_column FROM orders"
        return {"sql": sql, "explanation": "Counts orders by status.", "followups": ["Which status is most common?"]}
    exact = PREDICTIVE_EXAMPLES.get(question.strip().rstrip("?"))
    if exact:                                            # a sample's verified predictive question, before the keyword rules below
        sql = _pick([s for s, _ in exact], system + user)
        analysis = next(a for s, a in exact if s == sql)
        return {"sql": sql, "explanation": f"Prepares the data for a {analysis['type']} analysis.", "analysis": analysis,
                "followups": ["What drives this?", "Any unusual days?"]}
    for key, sql, analysis in PREDICTIVE:
        if key in question:
            return {"sql": sql, "explanation": f"Prepares the data for a {analysis['type']} analysis.", "analysis": analysis,
                    "followups": ["What drives order value?", "Segment our customers", "Any unusual days?"]}
    if question.strip().rstrip("?") in {k.rstrip("?") for k in SAP}:
        sql = _pick(next(v for k, v in SAP.items() if k.rstrip("?") == question.strip().rstrip("?")), system + user)
        fmcg = any(t in sql for t in ("invoice_lines", "FROM invoices", "payments"))
        return {"sql": sql, "explanation": "Answers the question from the invoices, invoice lines and payments of the FMCG distributor."
                if fmcg else "Answers the question from the SAP sales and finance tables.",
                "followups": ["Show the open sales order backlog by sales organisation", "Which customers have the most overdue receivables?"]}
    for key, sql in RULES:
        if key in question:
            if sql is None:
                return {"sql": "", "clarification": "This data model has no weather data. Did you mean sales by region?"}
            return {"sql": sql, "explanation": f"Answers the question using the '{key}' pattern.",
                    "followups": ["How does this split by region?", "Show the monthly trend", "Who are the top customers?"]}
    return {"sql": "SELECT COUNT(*) AS total_orders FROM orders", "explanation": "Counts all orders.",
            "followups": ["How many orders by status?", "What is revenue by category?"]}


async def _latency():
    """FAKE_LLM_DELAY=1.5 makes the stand-in answer in about that many seconds (used for the demo video)."""
    delay = float(os.environ.get("FAKE_LLM_DELAY", "0"))
    if delay:
        await asyncio.sleep(delay * random.uniform(0.75, 1.25))


@app.post("/v1/chat/completions")
async def completions(request: Request):
    body = await request.json()
    REQUESTS.append(body)
    await _latency()
    msgs = {m["role"]: m["content"] for m in body["messages"]}
    ans = answer(msgs.get("system", ""), msgs.get("user", ""))
    content = ans.get("raw") or json.dumps(ans)
    return {"id": "fake", "object": "chat.completion", "model": body.get("model"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": sum(len(m["content"]) for m in body["messages"]) // 4,
                      "completion_tokens": len(content) // 4, "total_tokens": 0}}


@app.post("/v1/messages")
async def anthropic_messages(request: Request):
    """Anthropic Messages API shape, so the Claude provider path can be exercised offline."""
    body = await request.json()
    REQUESTS.append(body)
    await _latency()
    system = body.get("system") if isinstance(body.get("system"), str) else json.dumps(body.get("system"))
    user = body["messages"][-1]["content"]
    user = user if isinstance(user, str) else " ".join(b.get("text", "") for b in user)
    ans = answer(system or "", user)
    text = ans.get("raw") or json.dumps(ans)
    return {"id": "msg_fake", "type": "message", "role": "assistant", "model": body.get("model"),
            "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 900, "output_tokens": 60, "cache_read_input_tokens": 0,
                      "cache_creation_input_tokens": 0}}


@app.get("/requests")
def requests():
    return REQUESTS


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")
