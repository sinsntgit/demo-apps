"""Rebuild the FMCG sample's training (fmcg_training.json) for data version 2: credit and debit notes, receipts allocated to
invoices, bounced cheques, money received on account, write-offs and cancelled invoices.

Every changed verified example, note and measure keeps the text it replaces ("replaces"), so an existing installation's
one-time upgrade (main.upgrade_sample_data) changes only what nobody has edited. Run after generate_fmcg.py:

    python sample_data/build_fmcg_training.py
"""
import json
from pathlib import Path

P = Path(__file__).parent / "fmcg_training.json"
spec = json.loads(P.read_text(encoding="utf-8"))
AS_OF = "DATE '2026-10-31'"

# ---- shared building blocks -----------------------------------------------------------------------------------------------
# sales movements: invoice lines of issued invoices, less credit-note lines (returns and price adjustments) on the credit note date
SALES = """sales AS (
  SELECT i.invoice_date AS sale_date, i.customer_id, l.sku, l.quantity, l.net_amount, l.cogs_amount
  FROM invoice_lines l JOIN invoices i ON i.invoice_no = l.invoice_no
  WHERE i.status = 'Issued'
  UNION ALL
  SELECT n.credit_note_date, n.customer_id, c.sku, -c.quantity, -c.net_amount, -c.cogs_amount
  FROM credit_note_lines c JOIN credit_notes n ON n.credit_note_no = c.credit_note_no
)"""
# what is still owed on each issued invoice at the as-of date
OPEN = f"""open_items AS (
  SELECT i.invoice_no, i.customer_id, i.due_date,
         i.invoice_total
         + COALESCE((SELECT SUM(d.amount) FROM debit_notes d WHERE d.invoice_no = i.invoice_no AND d.debit_note_date <= {AS_OF}), 0)
         - COALESCE((SELECT SUM(n.total_amount) FROM credit_notes n WHERE n.invoice_no = i.invoice_no AND n.credit_note_date <= {AS_OF}), 0)
         - COALESCE((SELECT SUM(p.amount) FROM payments p JOIN receipts r ON r.receipt_id = p.receipt_id
                     WHERE p.invoice_no = i.invoice_no AND p.payment_date <= {AS_OF}
                       AND NOT (r.status = 'Bounced' AND r.bounced_date <= {AS_OF})), 0)
         - COALESCE((SELECT SUM(w.amount) FROM write_offs w WHERE w.invoice_no = i.invoice_no AND w.write_off_date <= {AS_OF}), 0) AS outstanding,
         DATE_DIFF('day', i.due_date, {AS_OF}) AS days_overdue
  FROM invoices i
  WHERE i.status = 'Issued' AND i.invoice_date <= {AS_OF}
)"""
# money received and not (yet) allocated to any invoice, per customer
UNALLOCATED = f"""unallocated AS (
  SELECT r.customer_id, SUM(r.amount - COALESCE((SELECT SUM(p.amount) FROM payments p WHERE p.receipt_id = r.receipt_id), 0)) AS unallocated
  FROM receipts r
  WHERE r.status = 'Cleared' AND r.receipt_date <= {AS_OF}
  GROUP BY 1
)"""

NEW_SQL = {
 "What is monthly net sales?":
  f"WITH {SALES}\nSELECT DATE_TRUNC('month', sale_date) AS month, ROUND(SUM(net_amount), 2) AS net_sales\nFROM sales\nGROUP BY 1\nORDER BY 1",
 "What is sales by product category?":
  f"WITH {SALES}\nSELECT p.category, ROUND(SUM(s.net_amount), 2) AS net_sales, SUM(s.quantity) AS units\nFROM sales s\nJOIN products p ON p.sku = s.sku\n"
  "GROUP BY 1\nORDER BY net_sales DESC",
 "Which customers generate the highest gross profit?":
  f"WITH {SALES}\nSELECT c.customer_name, c.channel, c.region, ROUND(SUM(s.net_amount), 2) AS net_sales,\n"
  "       ROUND(SUM(s.net_amount - s.cogs_amount), 2) AS gross_profit,\n"
  "       ROUND(100 * SUM(s.net_amount - s.cogs_amount) / SUM(s.net_amount), 1) AS gross_margin_pct\n"
  "FROM sales s\nJOIN customers c ON c.customer_id = s.customer_id\nGROUP BY 1, 2, 3\nORDER BY gross_profit DESC\nLIMIT 15",
 "Which products have declining gross margins?":
  f"WITH {SALES},\nm AS (\n  SELECT p.product_name, p.category,\n"
  "         CASE WHEN s.sale_date >= DATE '2026-08-01' THEN 'recent' ELSE 'prior' END AS period,\n"
  "         SUM(s.net_amount) AS net_sales, SUM(s.net_amount - s.cogs_amount) AS gross_profit\n"
  "  FROM sales s JOIN products p ON p.sku = s.sku\n  WHERE s.sale_date BETWEEN DATE '2026-05-01' AND DATE '2026-10-31'\n  GROUP BY 1, 2, 3\n), w AS (\n"
  "  SELECT product_name, category,\n"
  "         100 * SUM(CASE WHEN period = 'prior' THEN gross_profit END) / SUM(CASE WHEN period = 'prior' THEN net_sales END) AS margin_prior,\n"
  "         100 * SUM(CASE WHEN period = 'recent' THEN gross_profit END) / SUM(CASE WHEN period = 'recent' THEN net_sales END) AS margin_recent\n"
  "  FROM m GROUP BY 1, 2\n)\n"
  "SELECT product_name, category, ROUND(margin_prior, 1) AS margin_pct_may_jul, ROUND(margin_recent, 1) AS margin_pct_aug_oct,\n"
  "       ROUND(margin_recent - margin_prior, 1) AS change_in_points\nFROM w\nWHERE margin_recent - margin_prior <= -0.5\nORDER BY change_in_points",
 "What is outstanding receivables by ageing bucket?":
  f"WITH {OPEN}\nSELECT CASE WHEN days_overdue <= 0 THEN 'Not yet due' WHEN days_overdue <= 30 THEN '1-30 days' WHEN days_overdue <= 60 THEN '31-60 days'\n"
  "            WHEN days_overdue <= 90 THEN '61-90 days' ELSE 'Over 90 days' END AS ageing_bucket,\n"
  "       ROUND(SUM(outstanding), 2) AS outstanding, COUNT(*) AS invoices\nFROM open_items\nWHERE outstanding > 0.5\nGROUP BY 1\nORDER BY MIN(days_overdue)",
 "Which customers have overdue balances above 60 days?":
  f"WITH {OPEN}\nSELECT c.customer_name, c.region, c.channel, c.credit_limit,\n"
  "       ROUND(SUM(CASE WHEN o.days_overdue > 60 THEN o.outstanding ELSE 0 END), 2) AS overdue_over_60_days,\n"
  "       ROUND(SUM(o.outstanding), 2) AS total_outstanding\nFROM open_items o\nJOIN customers c ON c.customer_id = o.customer_id\n"
  "WHERE o.outstanding > 0.5\nGROUP BY 1, 2, 3, 4\nHAVING SUM(CASE WHEN o.days_overdue > 60 THEN o.outstanding ELSE 0 END) > 0\nORDER BY overdue_over_60_days DESC",
 "What is net sales by region?":
  f"WITH {SALES}\nSELECT c.region, ROUND(SUM(s.net_amount), 2) AS net_sales\nFROM sales s\nJOIN customers c ON c.customer_id = s.customer_id\n"
  "GROUP BY 1\nORDER BY net_sales DESC",
 "What is net sales and gross margin by channel?":
  f"WITH {SALES}\nSELECT c.channel, ROUND(SUM(s.net_amount), 2) AS net_sales, ROUND(SUM(s.net_amount - s.cogs_amount), 2) AS gross_profit,\n"
  "       ROUND(100 * SUM(s.net_amount - s.cogs_amount) / SUM(s.net_amount), 1) AS gross_margin_pct\nFROM sales s\n"
  "JOIN customers c ON c.customer_id = s.customer_id\nGROUP BY 1\nORDER BY net_sales DESC",
 "What is gross margin by product category?":
  f"WITH {SALES}\nSELECT p.category, ROUND(SUM(s.net_amount), 2) AS net_sales, ROUND(SUM(s.net_amount - s.cogs_amount), 2) AS gross_profit,\n"
  "       ROUND(100 * SUM(s.net_amount - s.cogs_amount) / SUM(s.net_amount), 1) AS gross_margin_pct\nFROM sales s\nJOIN products p ON p.sku = s.sku\n"
  "GROUP BY 1\nORDER BY gross_margin_pct DESC",
 "What is the monthly gross margin percentage?":
  f"WITH {SALES}\nSELECT DATE_TRUNC('month', sale_date) AS month, ROUND(SUM(net_amount), 2) AS net_sales,\n"
  "       ROUND(100 * SUM(net_amount - cogs_amount) / SUM(net_amount), 1) AS gross_margin_pct\nFROM sales\nGROUP BY 1\nORDER BY 1",
 "What are the top 10 products by net sales this financial year?":
  f"WITH {SALES}\nSELECT p.product_name, p.category, ROUND(SUM(s.net_amount), 2) AS net_sales, SUM(s.quantity) AS units\nFROM sales s\n"
  "JOIN products p ON p.sku = s.sku\nWHERE s.sale_date BETWEEN DATE '2026-04-01' AND DATE '2026-10-31'\nGROUP BY 1, 2\nORDER BY net_sales DESC\nLIMIT 10",
 "How much was collected each month?":
  "SELECT DATE_TRUNC('month', receipt_date) AS month, ROUND(SUM(amount), 2) AS collected\nFROM receipts\n"
  f"WHERE status = 'Cleared' AND receipt_date <= {AS_OF}\nGROUP BY 1\nORDER BY 1",
 "Which customers are over their credit limit?":
  f"WITH {OPEN},\n{UNALLOCATED},\nbalance AS (\n  SELECT customer_id, SUM(outstanding) AS invoices_outstanding FROM open_items WHERE outstanding > 0.5 GROUP BY 1\n)\n"
  "SELECT c.customer_name, c.channel, c.credit_limit,\n       ROUND(b.invoices_outstanding - COALESCE(u.unallocated, 0), 2) AS total_outstanding,\n"
  "       ROUND(b.invoices_outstanding - COALESCE(u.unallocated, 0) - c.credit_limit, 2) AS over_limit_by\n"
  "FROM balance b\nJOIN customers c ON c.customer_id = b.customer_id\nLEFT JOIN unallocated u ON u.customer_id = b.customer_id\n"
  "WHERE b.invoices_outstanding - COALESCE(u.unallocated, 0) > c.credit_limit\nORDER BY over_limit_by DESC",
 "What is total outstanding receivables by region?":
  f"WITH {OPEN}\nSELECT c.region, ROUND(SUM(o.outstanding), 2) AS outstanding,\n"
  "       ROUND(SUM(CASE WHEN o.days_overdue > 0 THEN o.outstanding ELSE 0 END), 2) AS overdue\n"
  "FROM open_items o\nJOIN customers c ON c.customer_id = o.customer_id\nWHERE o.outstanding > 0.5\nGROUP BY 1\nORDER BY outstanding DESC",
 "What is net sales by financial year?":
  f"WITH {SALES}\nSELECT CASE WHEN sale_date >= DATE '2026-04-01' THEN 'FY 2026-27 (Apr-Oct)' ELSE 'FY 2025-26' END AS financial_year,\n"
  "       ROUND(SUM(net_amount), 2) AS net_sales\nFROM sales\nGROUP BY 1\nORDER BY 1",
}
NEW_EXAMPLES = [
 ("How much money have we received that is not yet allocated to an invoice?",
  f"WITH {UNALLOCATED}\nSELECT c.customer_name, c.channel, ROUND(u.unallocated, 2) AS unallocated\nFROM unallocated u\n"
  "JOIN customers c ON c.customer_id = u.customer_id\nWHERE u.unallocated > 0.5\nORDER BY unallocated DESC"),
 ("Which cheques bounced and for how much?",
  "SELECT r.receipt_id, c.customer_name, r.receipt_date, r.bounced_date, r.amount\nFROM receipts r\nJOIN customers c ON c.customer_id = r.customer_id\n"
  f"WHERE r.status = 'Bounced' AND r.bounced_date <= {AS_OF}\nORDER BY r.bounced_date"),
 ("What were the credit notes by reason this financial year?",
  "SELECT reason, COUNT(*) AS credit_notes, ROUND(SUM(net_amount), 2) AS credit_note_net, ROUND(SUM(total_amount), 2) AS credit_note_total\n"
  "FROM credit_notes\nWHERE credit_note_date BETWEEN DATE '2026-04-01' AND DATE '2026-10-31'\nGROUP BY 1\nORDER BY credit_note_net DESC"),
 ("How much was written off, by reason?",
  f"SELECT reason, COUNT(*) AS write_offs, ROUND(SUM(amount), 2) AS written_off\nFROM write_offs\nWHERE write_off_date <= {AS_OF}\nGROUP BY 1\nORDER BY written_off DESC"),
 ("How many invoices were cancelled, and for how much?",
  "SELECT COUNT(*) AS cancelled_invoices, ROUND(SUM(net_amount), 2) AS cancelled_net_amount\nFROM invoices\nWHERE status = 'Cancelled'"),
]

# ---- examples: changed ones keep what they replace; new ones are added ------------------------------------------------------
for e in spec["examples"]:
    if e["question"] in NEW_SQL and e["sql"] != NEW_SQL[e["question"]]:
        e.setdefault("replaces", e["sql"])
        e["sql"] = NEW_SQL[e["question"]]
have = {e["question"] for e in spec["examples"]}
spec["examples"] += [{"question": q, "sql": s, "added_later": True} for q, s in NEW_EXAMPLES if q not in have]

# ---- field dictionary -------------------------------------------------------------------------------------------------------
dict_v2 = """customers: one row per trade customer. customer_id (key), customer_name, channel (Modern Trade, General Trade, Wholesale, E-commerce), region (North, South, East, West), city, payment_terms_days (days after the invoice date the invoice falls due), credit_limit (INR).
products: one row per product (SKU). sku (key), product_name, category (Beverages, Snacks, Personal Care, Home Care, Dairy, Staples), brand, mrp (maximum retail price per unit, INR), selling_price (list price to the trade per unit before GST, INR), gst_rate (%), case_size (units per case).
invoices: one row per sales invoice. invoice_no (key, unique), invoice_date, customer_id (-> customers), due_date, net_amount (before GST, INR), gst_amount, invoice_total (net_amount + gst_amount), status (Issued or Cancelled - a cancelled invoice counts for nothing).
invoice_lines: one row per product on an invoice. invoice_no (-> invoices), line_no, sku (-> products), quantity (units), unit_price (INR before GST), gross_amount (quantity x unit_price), discount_amount (trade discount), net_amount (gross_amount - discount_amount), gst_amount, cogs_amount (cost of goods sold, INR).
credit_notes: one row per credit note against an invoice. credit_note_no (key), credit_note_date, customer_id, invoice_no (-> invoices), reason (Return or Price adjustment), net_amount (before GST), gst_amount, total_amount (what the customer no longer owes).
credit_note_lines: credit_note_no (-> credit_notes), line_no, sku, quantity (units returned; 0 for a price adjustment), net_amount, gst_amount, cogs_amount (cost of returned goods, back in stock; 0 for a price adjustment).
debit_notes: one row per debit note. debit_note_no (key), debit_note_date, customer_id, invoice_no (-> invoices), reason (Freight recovery, Late payment interest), amount (INR, owed in addition to the invoice; not sales).
receipts: one row per receipt of money from a customer. receipt_id (key), customer_id, receipt_date, amount (INR, includes GST), method (NEFT, RTGS, Cheque, UPI), status (Cleared or Bounced), bounced_date (when a cheque bounced).
payments: how each receipt is allocated to invoices. payment_id (key), receipt_id (-> receipts), invoice_no (-> invoices), payment_date (= the receipt date), amount, method. One receipt can pay several invoices; a receipt with no rows here is money received on account, not yet allocated.
write_offs: one row per write-off of an invoice balance. write_off_no (key), invoice_no (-> invoices), write_off_date, amount, reason (Short payment, Bad debt)."""
d0 = spec["dictionary"][0]
if d0["content"] != dict_v2:
    d0.setdefault("replaces", d0["content"])
    d0["content"] = dict_v2

# ---- business notes ---------------------------------------------------------------------------------------------------------
NOTES = {
 "Net sales": "Net sales = invoice lines of issued invoices (quantity x unit price minus trade discounts, before GST) minus credit notes "
              "(returns and price adjustments, credit_note_lines.net_amount), each on its own date: invoices on the invoice date, credit notes on "
              "the credit note date. Cancelled invoices count for nothing. GST is never part of sales; debit notes are not sales.",
 "Gross profit and gross margin": "Gross profit = net sales minus cost of goods sold, where returned goods' cost (credit_note_lines.cogs_amount) is "
              "taken off the cost. Gross margin % = 100 x gross profit / net sales, always computed from the sums (never an average of line or "
              "product margins).",
 "Outstanding receivables": "What a customer still owes on an issued invoice at the as-of date = invoice_total (with GST) plus its debit notes, minus "
              "its credit notes (total_amount), minus payments allocated to it from receipts that did not bounce (a payment from a bounced receipt "
              "was never received), minus write-offs, all dated on or before the as-of date. Only invoices with more than 0.50 outstanding are open. "
              "Money received on account (receipts not allocated to any invoice) lowers the customer's balance but not the ageing of any invoice.",
}
for d in spec["documentation"]:
    if d["title"] in NOTES and d["content"] != NOTES[d["title"]]:
        d.setdefault("replaces", d["content"])
        d["content"] = NOTES[d["title"]]
NEW_NOTES = [
 ("Credit notes", "A credit note reduces what an invoice's customer owes: Return (goods sent back; the units and their cost go back to stock) or "
                  "Price adjustment (a price correction; no units). It reduces net sales on its own date, by product through credit_note_lines."),
 ("Receipts, allocations and money on account", "A receipt is money received from a customer (receipts). payments shows how each receipt is "
                  "allocated to invoices: one receipt can pay several invoices. A receipt with no allocation is money on account, not yet matched "
                  "to an invoice. Collections = receipts with status Cleared, on the receipt date."),
 ("Bounced cheques", "A receipt with status Bounced never brought money: its allocations stay in payments but must not reduce an invoice's "
                  "outstanding. Most bounced cheques are replaced by a new receipt."),
 ("Write-offs and cancelled invoices", "write_offs reduce an invoice's outstanding (Short payment: a small difference accepted; Bad debt: an amount "
                  "not expected to be paid). An invoice with status Cancelled is void: no sales, no receivable."),
]
titles = {d["title"] for d in spec["documentation"]}
spec["documentation"] += [{"title": t, "content": c, "added_later": True} for t, c in NEW_NOTES if t not in titles]

# ---- measures ---------------------------------------------------------------------------------------------------------------
MEAS = {
 "net_sales": {"formula": "Invoice lines of issued invoices (gross minus trade discounts, excluding GST) minus credit notes for returns and "
                          "price adjustments, each on its own date. Cancelled invoices and debit notes are not sales.",
               "sql_expression": "SUM(invoice_lines.net_amount) for issued invoices - SUM(credit_note_lines.net_amount)",
               "source_fields": ["invoice_lines.net_amount", "invoices.status", "credit_note_lines.net_amount"]},
 "gross_profit": {"formula": "Net sales minus cost of goods sold, with the cost of returned goods taken off the cost.",
                  "sql_expression": "SUM(net_amount - cogs_amount) over invoice lines of issued invoices and (negated) credit note lines",
                  "source_fields": ["invoice_lines.net_amount", "invoice_lines.cogs_amount", "credit_note_lines.net_amount", "credit_note_lines.cogs_amount"]},
 "units": {"formula": "Units sold (not cases), less units returned.", "sql_expression": "SUM(invoice_lines.quantity) - SUM(credit_note_lines.quantity)",
           "source_fields": ["invoice_lines.quantity", "credit_note_lines.quantity"]},
 "outstanding": {"formula": "Invoice total including GST plus debit notes, minus credit notes, minus payments from receipts that did not bounce, "
                            "minus write-offs, up to the as-of date; only issued invoices with more than ₹0.50 outstanding. Money on account lowers "
                            "a customer's balance, not an invoice's ageing.",
                 "sql_expression": "invoice_total + debit notes - credit notes(total_amount) - allocations of non-bounced receipts - write-offs, per invoice",
                 "source_fields": ["invoices.invoice_total", "debit_notes.amount", "credit_notes.total_amount", "payments.amount", "receipts.status",
                                   "write_offs.amount"]},
 "collected": {"formula": "Receipts with status Cleared, on the receipt date, including money on account; bounced cheques are not collections.",
               "sql_expression": "SUM(receipts.amount) WHERE status = 'Cleared'", "source_fields": ["receipts.amount", "receipts.status", "receipts.receipt_date"]},
}
for m in spec["measures"]:
    new = MEAS.get(m["key"])
    if new and any(m.get(k) != v for k, v in new.items()):
        m.setdefault("replaces", {k: m.get(k) for k in new})
        m.update(new)
    if m["key"] in ("net_sales", "gross_profit"):          # decided in data version 2 for the sample: returns and price adjustments are deducted
        for a in m.get("assumptions", []):
            if a["text"].startswith("Should net sales also deduct returns"):
                a.update(text="Sample: returns and price adjustments are deducted (credit notes). For a real business, confirm whether "
                              "scheme or promotional payouts are deducted too.", status="open")
keys = {m["key"] for m in spec["measures"]}
for m in [
 {"key": "unallocated", "name": "Money on account (unallocated receipts)", "unit": "currency", "aggregation": "semi_additive",
  "formula": "Cleared receipts not (yet) allocated to any invoice, up to the as-of date.", "columns": ["unallocated", "unallocated_receipts"],
  "sql_expression": "receipts.amount - SUM(payments.amount for that receipt), for cleared receipts", "source_fields": ["receipts.amount", "payments.amount"],
  "grain": "receipt, at the as-of date", "date_basis": "as-of date", "owner": "Finance", "added_later": True},
 {"key": "written_off", "name": "Written off", "unit": "currency", "aggregation": "additive", "formula": "Invoice balances written off (short payments and bad debt).",
  "sql_expression": "SUM(write_offs.amount)", "columns": ["written_off"], "source_fields": ["write_offs.amount"], "grain": "write-off",
  "date_basis": "write-off date", "owner": "Finance", "added_later": True},
]:
    if m["key"] not in keys:
        spec["measures"].append(m)
spec["data_version"] = 2
spec["description"] = ("Illustrative, invented data: an FMCG distributor in India (customers, products, invoices and lines, credit and debit notes, "
                       "receipts and how they are allocated, write-offs), April 2025 to October 2026, amounts in Indian rupees. Every figure is made up "
                       "for demonstration.")
P.write_text(json.dumps(spec, indent=1, ensure_ascii=False), encoding="utf-8")
print(len(spec["examples"]), "examples,", len(spec["documentation"]), "notes,", len(spec["measures"]), "measures")
