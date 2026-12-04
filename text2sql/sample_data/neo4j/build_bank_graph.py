"""Writes bank_risk_graph.cypher: an invented retail-bank graph (customers, accounts, transactions, merchants, devices,
referrals) made for the predictive questions (forecast, churn, drivers, spend, segments, anomalies). Deterministic: no rand().
Run: python sample_data/neo4j/build_bank_graph.py"""
import pathlib

def R(x, s):
    """A repeatable pseudo-random number between 0 and 1 from a number and a salt (written out in the Cypher)."""
    return f"(abs(sin(({x}) * 12.9898 + {s} * 78.233) * 43758.5453) % 1.0)"

HEAD = """// AskData sample graph for predictive analysis: a small retail bank - all invented, nothing real.
// 300 customers, ~400 accounts, ~5,000 transactions (Jan 2025 - Oct 2026), 40 merchants, devices and referrals.
// Run it once in Neo4j Browser (or Neo4j Desktop's query tool) on an EMPTY database you use for trying things out.
// It only creates the sample; AskData itself never writes to your graph. It uses sin() instead of rand(), so every run
// builds exactly the same graph. Stories built into it: transaction value grows month by month; customers with a short
// tenure, low engagement or a low credit score churn more; richer, longer-standing customers are more active; a festive-sale day (1 Nov 2025) and a fraud burst
// (14-15 Mar 2026) stand out in the daily totals; seven customers share one device and move large amounts that burst.
"""
S = []
S.append("CREATE INDEX merchant_id IF NOT EXISTS FOR (m:Merchant) ON (m.merchant_id)")
S.append("CREATE INDEX customer_no IF NOT EXISTS FOR (c:Customer) ON (c.customer_no)")
S.append(f"""UNWIND range(1, 40) AS m
WITH m, ['Grocery','Fuel','Dining','Travel','Online shopping','Utilities','Electronics','Healthcare'] AS cats,
     ['Pune','Mumbai','Chennai','Delhi','Bengaluru','Kolkata'] AS cities
CREATE (:Merchant {{merchant_id: m, name: cats[m % 8] + ' ' + toString(m), category: cats[m % 8], city: cities[m % 6]}})""")
tenure = f"3 + toInteger({R('i',2)} * 96)"
S.append(f"""UNWIND range(1, 300) AS i
WITH i, ['Aarav','Diya','Rohan','Meera','Kabir','Ananya','Vihaan','Isha','Arjun','Saanvi','Reyansh','Kiara','Aditya','Navya','Dev','Tara','Ishaan','Myra','Krish','Zoya'] AS firsts,
     ['Sharma','Iyer','Khan','Patel','Nair','Reddy','Gupta','Mehta','Das','Bose','Menon','Kapoor','Joshi','Rao','Singh'] AS lasts,
     ['Pune','Mumbai','Chennai','Delhi','Bengaluru','Kolkata'] AS cities
WITH i, firsts[i % 20] + ' ' + lasts[(i / 20) % 15] AS name, cities[toInteger({R('i',7)} * 6)] AS city,
     21 + toInteger({R('i',1)} * 44) AS age, {tenure} AS tenure, 520 + toInteger({R('i',4)} * 330) AS score,
     1000 * toInteger((250000 + {R('i',3)} * 1750000) / 1000) AS income, {R('i',5)} AS luck, {R('i',6)} AS noise
WITH i, name, city, age, tenure, score, income, noise,
     0.4 * (income - 250000) / 1750000.0 + 0.25 * (tenure - 3) / 96.0 + 0.35 * luck AS engagement
WITH i, name, city, age, tenure, score, income, engagement,
     0.45 * (1 - engagement) + (CASE WHEN tenure < 18 THEN 0.25 ELSE 0 END) + (CASE WHEN score < 600 THEN 0.15 ELSE 0 END) + 0.2 * noise AS risk
CREATE (:Customer {{customer_no: i, customer_id: 'C' + right('00' + toString(i), 3), name: name, city: city, age: age,
                   tenure_months: tenure, income: income, credit_score: score, engagement_score: toInteger(engagement * 100),
                   churned: CASE WHEN risk > 0.5 THEN 'Yes' ELSE 'No' END}})""")
S.append(f"""MATCH (c:Customer)
WITH c, CASE WHEN {R('c.customer_no',8)} > 0.65 THEN 2 ELSE 1 END AS n
UNWIND range(1, n) AS k
CREATE (c)-[:OWNS]->(:Account {{account_id: 'AC-' + c.customer_id + '-' + toString(k), type: ['Savings','Current','Credit card'][(c.customer_no + k) % 3],
       opened: date('2026-10-31') - duration({{months: c.tenure_months}}), balance: toInteger({R('c.customer_no * 10 + k',9)} * 500000)}})""")
S.append(f"""MATCH (c:Customer)
WITH c, CASE WHEN c.customer_no >= 291 AND c.customer_no <= 297 THEN 'DEV-RING-01'
             WHEN c.customer_no >= 21 AND c.customer_no <= 40 THEN 'DEV-FAM-' + toString(c.customer_no / 2)
             ELSE 'DEV-' + c.customer_id END AS did
MERGE (d:Device {{device_id: did}}) ON CREATE SET d.type = ['Android','iOS','Web'][c.customer_no % 3]
CREATE (c)-[:USES]->(d)""")
S.append(f"""MATCH (c:Customer) WHERE c.customer_no > 20 AND {R('c.customer_no',15)} < 0.35
MATCH (r:Customer {{customer_no: 1 + toInteger({R('c.customer_no',16)} * (c.customer_no - 1))}})
CREATE (r)-[:REFERRED]->(c)""")
seed = "c.customer_no * 97 + k * 13 + toInteger(right(a.account_id, 1)) * 5"
S.append(f"""MATCH (c:Customer)-[:OWNS]->(a:Account)
WITH c, a, 1 + toInteger(c.engagement_score * 0.24) AS n
UNWIND range(1, n) AS k
WITH c, a, k, {seed} AS s
MATCH (m:Merchant {{merchant_id: 1 + toInteger({R('s',14)} * 40)}})
CREATE (a)-[:MADE]->(:Transaction {{txn_id: 'T-' + c.customer_id + '-' + right(a.account_id, 1) + '-' + toString(k),
       date: date('2025-01-01') + duration({{days: toInteger(669 * {R('s',11)} ^ 0.5)}}),
       amount: toInteger(120 + ({R('s',12)} ^ 3) * 5000 * (0.4 + c.income / 1000000.0)),
       channel: ['UPI','Card','NetBanking','ATM'][toInteger({R('s',13)} * 4)], status: 'Settled'}})-[:AT]->(m)""")
S.append(f"""// the festive sale: one busy day of online shopping
MATCH (c:Customer)-[:OWNS]->(a:Account) WHERE c.customer_no % 4 = 0
WITH a, {R('c.customer_no',21)} AS r WHERE r < 0.5
MATCH (m:Merchant {{merchant_id: 4 + 8 * (toInteger(r * 10) % 5)}})
CREATE (a)-[:MADE]->(:Transaction {{txn_id: 'T-FEST-' + a.account_id, date: date('2025-11-01'), amount: toInteger(900 + r * 9000), channel: 'UPI', status: 'Settled'}})-[:AT]->(m)""")
S.append(f"""// the fraud burst: seven customers sharing one device move large amounts to online shops in two days
MATCH (c:Customer)-[:OWNS]->(a:Account) WHERE c.customer_no >= 291 AND c.customer_no <= 297
UNWIND range(1, 6) AS k
MATCH (m:Merchant {{merchant_id: 4 + 8 * (k % 3)}})
CREATE (a)-[:MADE]->(:Transaction {{txn_id: 'T-BURST-' + a.account_id + '-' + toString(k), date: date('2026-03-14') + duration({{days: k % 2}}),
       amount: 30000 + toInteger({R('c.customer_no * 7 + k',22)} * 40000), channel: 'NetBanking', status: 'Flagged'}})-[:AT]->(m)""")
out = HEAD + "\n" + ";\n\n".join(s.replace("\n// ", "\n// ") for s in S) + ";\n"
path = pathlib.Path(__file__).with_name("bank_risk_graph.cypher")
path.write_text(out, encoding="utf-8")
print("wrote", path, len(out), "bytes")
