// AskData sample graph for predictive analysis: a small retail bank - all invented, nothing real.
// 300 customers, ~400 accounts, ~5,000 transactions (Jan 2025 - Oct 2026), 40 merchants, devices and referrals.
// Run it once in Neo4j Browser (or Neo4j Desktop's query tool) on an EMPTY database you use for trying things out.
// It only creates the sample; AskData itself never writes to your graph. It uses sin() instead of rand(), so every run
// builds exactly the same graph. Stories built into it: transaction value grows month by month; customers with a short
// tenure, low engagement or a low credit score churn more; richer, longer-standing customers are more active; a festive-sale day (1 Nov 2025) and a fraud burst
// (14-15 Mar 2026) stand out in the daily totals; seven customers share one device and move large amounts that burst.

CREATE INDEX merchant_id IF NOT EXISTS FOR (m:Merchant) ON (m.merchant_id);

CREATE INDEX customer_no IF NOT EXISTS FOR (c:Customer) ON (c.customer_no);

UNWIND range(1, 40) AS m
WITH m, ['Grocery','Fuel','Dining','Travel','Online shopping','Utilities','Electronics','Healthcare'] AS cats,
     ['Pune','Mumbai','Chennai','Delhi','Bengaluru','Kolkata'] AS cities
CREATE (:Merchant {merchant_id: m, name: cats[m % 8] + ' ' + toString(m), category: cats[m % 8], city: cities[m % 6]});

UNWIND range(1, 300) AS i
WITH i, ['Aarav','Diya','Rohan','Meera','Kabir','Ananya','Vihaan','Isha','Arjun','Saanvi','Reyansh','Kiara','Aditya','Navya','Dev','Tara','Ishaan','Myra','Krish','Zoya'] AS firsts,
     ['Sharma','Iyer','Khan','Patel','Nair','Reddy','Gupta','Mehta','Das','Bose','Menon','Kapoor','Joshi','Rao','Singh'] AS lasts,
     ['Pune','Mumbai','Chennai','Delhi','Bengaluru','Kolkata'] AS cities
WITH i, firsts[i % 20] + ' ' + lasts[(i / 20) % 15] AS name, cities[toInteger((abs(sin((i) * 12.9898 + 7 * 78.233) * 43758.5453) % 1.0) * 6)] AS city,
     21 + toInteger((abs(sin((i) * 12.9898 + 1 * 78.233) * 43758.5453) % 1.0) * 44) AS age, 3 + toInteger((abs(sin((i) * 12.9898 + 2 * 78.233) * 43758.5453) % 1.0) * 96) AS tenure, 520 + toInteger((abs(sin((i) * 12.9898 + 4 * 78.233) * 43758.5453) % 1.0) * 330) AS score,
     1000 * toInteger((250000 + (abs(sin((i) * 12.9898 + 3 * 78.233) * 43758.5453) % 1.0) * 1750000) / 1000) AS income, (abs(sin((i) * 12.9898 + 5 * 78.233) * 43758.5453) % 1.0) AS luck, (abs(sin((i) * 12.9898 + 6 * 78.233) * 43758.5453) % 1.0) AS noise
WITH i, name, city, age, tenure, score, income, noise,
     0.4 * (income - 250000) / 1750000.0 + 0.25 * (tenure - 3) / 96.0 + 0.35 * luck AS engagement
WITH i, name, city, age, tenure, score, income, engagement,
     0.45 * (1 - engagement) + (CASE WHEN tenure < 18 THEN 0.25 ELSE 0 END) + (CASE WHEN score < 600 THEN 0.15 ELSE 0 END) + 0.2 * noise AS risk
CREATE (:Customer {customer_no: i, customer_id: 'C' + right('00' + toString(i), 3), name: name, city: city, age: age,
                   tenure_months: tenure, income: income, credit_score: score, engagement_score: toInteger(engagement * 100),
                   churned: CASE WHEN risk > 0.5 THEN 'Yes' ELSE 'No' END});

MATCH (c:Customer)
WITH c, CASE WHEN (abs(sin((c.customer_no) * 12.9898 + 8 * 78.233) * 43758.5453) % 1.0) > 0.65 THEN 2 ELSE 1 END AS n
UNWIND range(1, n) AS k
CREATE (c)-[:OWNS]->(:Account {account_id: 'AC-' + c.customer_id + '-' + toString(k), type: ['Savings','Current','Credit card'][(c.customer_no + k) % 3],
       opened: date('2026-10-31') - duration({months: c.tenure_months}), balance: toInteger((abs(sin((c.customer_no * 10 + k) * 12.9898 + 9 * 78.233) * 43758.5453) % 1.0) * 500000)});

MATCH (c:Customer)
WITH c, CASE WHEN c.customer_no >= 291 AND c.customer_no <= 297 THEN 'DEV-RING-01'
             WHEN c.customer_no >= 21 AND c.customer_no <= 40 THEN 'DEV-FAM-' + toString(c.customer_no / 2)
             ELSE 'DEV-' + c.customer_id END AS did
MERGE (d:Device {device_id: did}) ON CREATE SET d.type = ['Android','iOS','Web'][c.customer_no % 3]
CREATE (c)-[:USES]->(d);

MATCH (c:Customer) WHERE c.customer_no > 20 AND (abs(sin((c.customer_no) * 12.9898 + 15 * 78.233) * 43758.5453) % 1.0) < 0.35
MATCH (r:Customer {customer_no: 1 + toInteger((abs(sin((c.customer_no) * 12.9898 + 16 * 78.233) * 43758.5453) % 1.0) * (c.customer_no - 1))})
CREATE (r)-[:REFERRED]->(c);

MATCH (c:Customer)-[:OWNS]->(a:Account)
WITH c, a, 1 + toInteger(c.engagement_score * 0.24) AS n
UNWIND range(1, n) AS k
WITH c, a, k, c.customer_no * 97 + k * 13 + toInteger(right(a.account_id, 1)) * 5 AS s
MATCH (m:Merchant {merchant_id: 1 + toInteger((abs(sin((s) * 12.9898 + 14 * 78.233) * 43758.5453) % 1.0) * 40)})
CREATE (a)-[:MADE]->(:Transaction {txn_id: 'T-' + c.customer_id + '-' + right(a.account_id, 1) + '-' + toString(k),
       date: date('2025-01-01') + duration({days: toInteger(669 * (abs(sin((s) * 12.9898 + 11 * 78.233) * 43758.5453) % 1.0) ^ 0.5)}),
       amount: toInteger(120 + ((abs(sin((s) * 12.9898 + 12 * 78.233) * 43758.5453) % 1.0) ^ 3) * 5000 * (0.4 + c.income / 1000000.0)),
       channel: ['UPI','Card','NetBanking','ATM'][toInteger((abs(sin((s) * 12.9898 + 13 * 78.233) * 43758.5453) % 1.0) * 4)], status: 'Settled'})-[:AT]->(m);

// the festive sale: one busy day of online shopping
MATCH (c:Customer)-[:OWNS]->(a:Account) WHERE c.customer_no % 4 = 0
WITH a, (abs(sin((c.customer_no) * 12.9898 + 21 * 78.233) * 43758.5453) % 1.0) AS r WHERE r < 0.5
MATCH (m:Merchant {merchant_id: 4 + 8 * (toInteger(r * 10) % 5)})
CREATE (a)-[:MADE]->(:Transaction {txn_id: 'T-FEST-' + a.account_id, date: date('2025-11-01'), amount: toInteger(900 + r * 9000), channel: 'UPI', status: 'Settled'})-[:AT]->(m);

// the fraud burst: seven customers sharing one device move large amounts to online shops in two days
MATCH (c:Customer)-[:OWNS]->(a:Account) WHERE c.customer_no >= 291 AND c.customer_no <= 297
UNWIND range(1, 6) AS k
MATCH (m:Merchant {merchant_id: 4 + 8 * (k % 3)})
CREATE (a)-[:MADE]->(:Transaction {txn_id: 'T-BURST-' + a.account_id + '-' + toString(k), date: date('2026-03-14') + duration({days: k % 2}),
       amount: 30000 + toInteger((abs(sin((c.customer_no * 7 + k) * 12.9898 + 22 * 78.233) * 43758.5453) % 1.0) * 40000), channel: 'NetBanking', status: 'Flagged'})-[:AT]->(m);
