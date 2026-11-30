"""Write the training files of the industry samples (generate_industries.py): field dictionary, business notes, verified
questions with their SQL (DuckDB), approved measures with open decisions, sample questions and the sample report.

    python sample_data/build_industry_training.py
"""
import json
from pathlib import Path

BASE = Path(__file__).parent
AS_OF = "DATE '2026-10-31'"
NOTE_SAMPLE = {"title": "Illustrative data", "content": "This is a demonstration data model. Every name and figure is invented and illustrative; "
                                                         "it describes no real business. Amounts are in Indian rupees (INR); the as-of date is 31 October 2026."}


def ageing(amount_sql, from_sql, days_sql, label="outstanding", count="invoices"):
    return f"""WITH items AS (
  SELECT {amount_sql} AS amount, {days_sql} AS days_overdue
  {from_sql}
)
SELECT CASE WHEN days_overdue <= 0 THEN 'Not yet due' WHEN days_overdue <= 30 THEN '1-30 days' WHEN days_overdue <= 60 THEN '31-60 days'
            WHEN days_overdue <= 90 THEN '61-90 days' ELSE 'Over 90 days' END AS ageing_bucket,
       ROUND(SUM(amount), 2) AS {label}, COUNT(*) AS {count}
FROM items
WHERE amount > 0.5
GROUP BY 1
ORDER BY MIN(days_overdue)"""


def receivables_measure(key="outstanding", name="Outstanding receivables", table="invoices"):
    return {"key": key, "name": name, "unit": "currency", "aggregation": "semi_additive",
            "formula": f"Invoice amounts not yet paid as of the as-of date (31 Oct 2026). A balance: it can be added up across customers or "
                       f"buckets, never across dates.",
            "sql_expression": f"SUM({table}.amount - {table}.paid_amount) for unpaid invoices", "columns": [key, "outstanding_amount", "overdue_amount"],
            "source_fields": [f"{table}.amount", f"{table}.paid_amount", f"{table}.due_date"], "grain": "invoice", "date_basis": "as-of date",
            "exclusions": "Paid invoices; balances under ₹0.50.", "assumptions": [{"text": "Are part-payments allocated to the oldest invoice first?", "status": "open"}],
            "owner": "Finance"}


def spec(key, name, industry, description, dictionary, notes, examples, pilot, measures, report):
    return {"name": name, "currency": "INR", "industry": industry, "description": description, "folder": key,
            "dictionary": [{"title": "Tables and fields", "content": dictionary}], "documentation": [NOTE_SAMPLE] + notes,
            "examples": [{"question": q, "sql": s} for q, s in examples], "pilot_questions": pilot,
            "sample_questions": [q for q, _ in examples], "measures": measures, "sample_report": report, "data_version": 1}


# ---- manufacturing -------------------------------------------------------------------------------------------------------
MFG = spec(
    "manufacturing", "Sample: Manufacturing", "manufacturing",
    "Illustrative, invented data: an auto-components maker in India with two plants (Pune, Chennai), 14 machines on four lines, daily "
    "production with downtime and scrap, OEM, aftermarket and export customers, sales orders, invoices and month-end inventory, "
    "April 2025 to October 2026, amounts in Indian rupees.",
    """products: one row per finished product. sku (key), product_name, product_family (Brake systems, Steering parts, Engine mounts, Filters, Gaskets and seals), standard_cost (INR per unit), list_price (INR per unit).
machines: one row per machine. machine_id (key), machine_name, line (production line), plant (Pune or Chennai), ideal_units_per_minute (rated speed).
production: one row per machine, shift and day. production_date, machine_id (-> machines), shift (Day or Night), sku (-> products), planned_minutes (480 a shift), run_minutes (planned minus downtime), downtime_minutes, units_produced (all units made, good and scrapped), units_scrapped.
customers: one row per customer. customer_id (key), customer_name, segment (OEM, Aftermarket, Export), region, payment_terms_days.
sales_orders: one row per order line. order_no (key), order_date, customer_id (-> customers), sku (-> products), quantity, unit_price (INR), net_amount (quantity x unit_price, before GST), status (Shipped, Open or Cancelled - only Shipped orders are sales), ship_date.
invoices: one row per invoice of a shipped order. invoice_no (key), order_no (-> sales_orders), customer_id, invoice_date (= ship date), due_date, amount (INR before GST), paid_amount (paid as of 31 Oct 2026), paid_date.
inventory: one row per item at each month-end. snapshot_date (month-end), item_code (a sku or a raw material RM01-RM06), item_type (Finished goods or Raw material), quantity_on_hand, unit_cost (INR).""",
    [{"title": "OEE (overall equipment effectiveness)", "content": "OEE = availability x performance x quality. Availability = run minutes / planned minutes; "
      "performance = units produced / (run minutes x the machine's ideal units per minute); quality = good units / units produced, where good units = "
      "units produced - units scrapped. Each part is a ratio of totals over the period, never an average of daily percentages."},
     {"title": "Scrap rate", "content": "Scrap rate = units scrapped / units produced, as a percentage of totals. Line C (pressing) has had higher scrap since June 2026."},
     {"title": "Net sales and gross margin", "content": "Net sales are shipped orders (status Shipped), invoiced on the ship date, before GST. Gross profit = "
      "net amount - quantity x standard cost. Cancelled and open orders are not sales."},
     {"title": "Receivables", "content": "Outstanding = invoice amount - paid amount, as of 31 October 2026. Days overdue = days from the due date to 31 October 2026."}],
    [("What is monthly production output?",
      "SELECT DATE_TRUNC('month', production_date) AS month, SUM(units_produced) AS units_produced, SUM(units_produced - units_scrapped) AS good_units\n"
      "FROM production\nGROUP BY 1\nORDER BY 1"),
     ("What is the scrap rate by product family?",
      "SELECT p.product_family, SUM(pr.units_produced) AS units_produced, SUM(pr.units_scrapped) AS units_scrapped,\n"
      "       ROUND(100.0 * SUM(pr.units_scrapped) / SUM(pr.units_produced), 2) AS scrap_rate_pct\n"
      "FROM production pr\nJOIN products p ON p.sku = pr.sku\nGROUP BY 1\nORDER BY scrap_rate_pct DESC"),
     ("What is OEE by production line?",
      "SELECT m.line,\n       ROUND(100.0 * SUM(p.run_minutes) / SUM(p.planned_minutes), 1) AS availability_pct,\n"
      "       ROUND(100.0 * SUM(p.units_produced) / SUM(p.run_minutes * m.ideal_units_per_minute), 1) AS performance_pct,\n"
      "       ROUND(100.0 * SUM(p.units_produced - p.units_scrapped) / SUM(p.units_produced), 1) AS quality_pct,\n"
      "       ROUND(100.0 * SUM(p.run_minutes) / SUM(p.planned_minutes) * SUM(p.units_produced) / SUM(p.run_minutes * m.ideal_units_per_minute)\n"
      "             * SUM(p.units_produced - p.units_scrapped) / SUM(p.units_produced), 1) AS oee_pct\n"
      "FROM production p\nJOIN machines m ON m.machine_id = p.machine_id\nGROUP BY 1\nORDER BY 1"),
     ("What is monthly net sales?",
      "SELECT DATE_TRUNC('month', invoice_date) AS month, ROUND(SUM(amount), 2) AS net_sales\nFROM invoices\nGROUP BY 1\nORDER BY 1"),
     ("What is gross margin by product family?",
      "SELECT p.product_family, ROUND(SUM(o.net_amount), 2) AS net_sales,\n       ROUND(SUM(o.net_amount - o.quantity * p.standard_cost), 2) AS gross_profit,\n"
      "       ROUND(100 * SUM(o.net_amount - o.quantity * p.standard_cost) / SUM(o.net_amount), 1) AS gross_margin_pct\n"
      "FROM sales_orders o\nJOIN products p ON p.sku = o.sku\nWHERE o.status = 'Shipped'\nGROUP BY 1\nORDER BY gross_profit DESC"),
     ("What is outstanding receivables by ageing bucket?",
      ageing("i.amount - i.paid_amount", f"FROM invoices i WHERE i.invoice_date <= {AS_OF}", f"DATE_DIFF('day', i.due_date, {AS_OF})")),
     ("Which machines had the most downtime?",
      "SELECT m.machine_name, m.line, ROUND(SUM(p.downtime_minutes) / 60.0, 1) AS downtime_hours,\n"
      "       ROUND(100.0 * SUM(p.downtime_minutes) / SUM(p.planned_minutes), 1) AS downtime_pct\n"
      "FROM production p\nJOIN machines m ON m.machine_id = p.machine_id\nGROUP BY 1, 2\nORDER BY downtime_hours DESC\nLIMIT 10"),
     ("What is net sales by customer segment?",
      "SELECT c.segment, ROUND(SUM(i.amount), 2) AS net_sales, COUNT(DISTINCT i.customer_id) AS customers\n"
      "FROM invoices i\nJOIN customers c ON c.customer_id = i.customer_id\nGROUP BY 1\nORDER BY net_sales DESC"),
     ("What is the inventory value by item type at the latest month-end?",
      "SELECT item_type, ROUND(SUM(quantity_on_hand * unit_cost), 2) AS inventory_value, COUNT(*) AS items\n"
      "FROM inventory\nWHERE snapshot_date = (SELECT MAX(snapshot_date) FROM inventory)\nGROUP BY 1\nORDER BY inventory_value DESC"),
     ("Which customers have the largest overdue balances?",
      "SELECT c.customer_name, c.segment, ROUND(SUM(i.amount - i.paid_amount), 2) AS overdue_amount, COUNT(*) AS overdue_invoices\n"
      f"FROM invoices i\nJOIN customers c ON c.customer_id = i.customer_id\nWHERE i.due_date < {AS_OF} AND i.amount - i.paid_amount > 0.5\n"
      "GROUP BY 1, 2\nORDER BY overdue_amount DESC\nLIMIT 10")],
    ["What is monthly production output?", "What is the scrap rate by product family?", "What is OEE by production line?", "What is monthly net sales?",
     "What is gross margin by product family?", "What is outstanding receivables by ageing bucket?"],
    [{"key": "units_produced", "name": "Units produced", "unit": "quantity", "aggregation": "additive", "formula": "All units made, good and scrapped.",
      "sql_expression": "SUM(production.units_produced)", "columns": ["units_produced"], "source_fields": ["production.units_produced"],
      "grain": "machine shift", "date_basis": "production date", "exclusions": "", "assumptions": [], "owner": "Operations"},
     {"key": "scrap_rate_pct", "name": "Scrap rate %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x units scrapped / units produced, as a ratio of totals - never an average of daily rates.",
      "sql_expression": "100.0 * SUM(production.units_scrapped) / NULLIF(SUM(production.units_produced), 0)", "columns": ["scrap_rate_pct"],
      "source_fields": ["production.units_scrapped", "production.units_produced"], "grain": "machine shift", "date_basis": "production date",
      "exclusions": "", "assumptions": [{"text": "Should rework that is later passed count as scrap?", "status": "open"}], "owner": "Quality"},
     {"key": "oee_pct", "name": "OEE %", "unit": "percentage", "aggregation": "ratio",
      "formula": "Availability x performance x quality, each a ratio of totals: run/planned minutes, units/(run minutes x ideal rate), good/all units.",
      "sql_expression": "100.0 * SUM(run_minutes)/SUM(planned_minutes) * SUM(units_produced)/SUM(run_minutes * ideal_units_per_minute) * SUM(units_produced - units_scrapped)/SUM(units_produced)",
      "columns": ["oee_pct"], "source_fields": ["production.run_minutes", "production.planned_minutes", "production.units_produced",
                                                "production.units_scrapped", "machines.ideal_units_per_minute"],
      "grain": "machine shift", "date_basis": "production date", "exclusions": "Sundays (no production planned).",
      "assumptions": [{"text": "Is planned maintenance excluded from planned minutes?", "status": "open"}], "owner": "Operations"},
     {"key": "net_sales", "name": "Net sales", "unit": "currency", "aggregation": "additive", "formula": "Invoices of shipped orders, before GST.",
      "sql_expression": "SUM(invoices.amount)", "columns": ["net_sales"], "source_fields": ["invoices.amount"], "grain": "invoice",
      "date_basis": "invoice date", "exclusions": "Open and cancelled orders.", "assumptions": [], "owner": "Finance"},
     {"key": "gross_margin_pct", "name": "Gross margin %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x (net amount - quantity x standard cost) / net amount for shipped orders, as a ratio of totals.",
      "sql_expression": "100 * SUM(net_amount - quantity * standard_cost) / NULLIF(SUM(net_amount), 0)", "columns": ["gross_margin_pct"],
      "source_fields": ["sales_orders.net_amount", "sales_orders.quantity", "products.standard_cost"], "grain": "order line", "date_basis": "order date",
      "exclusions": "", "assumptions": [{"text": "Standard cost, not actual cost: are variances posted separately?", "status": "open"}], "owner": "Finance"},
     receivables_measure()],
    {"title": "Plant and business review", "audience": "CFO"})

# ---- insurance -----------------------------------------------------------------------------------------------------------
INS = spec(
    "insurance", "Sample: Insurance", "insurance",
    "Illustrative, invented data: a general insurer in India - motor, health, property and travel policies sold through agents, brokers, "
    "bancassurance and online, with claims and monthly expenses, April 2025 to October 2026, amounts in Indian rupees.",
    """agents: one row per agent or broker. agent_id (key), agent_name, channel (Agent or Broker), branch (city), region.
policies: one row per policy. policy_no (key), product_line (Motor, Health, Property, Travel), channel (Agent, Broker, Bancassurance, Online), agent_id (-> agents; blank for bancassurance and online), branch, start_date, end_date, premium (gross written premium, INR), sum_insured, status (Active, Expired or Cancelled - cancelled policies earn no premium), is_renewal (Yes/No).
claims: one row per claim. claim_no (key), policy_no (-> policies), product_line, loss_date, reported_date, status (Open, Settled or Rejected), claimed_amount, paid_amount (settled claims), settled_date, reserve_amount (estimate still held for open claims).
expenses: one row per month and product line. month (first day), product_line, commission, operating_expense (INR).""",
    [{"title": "Gross written premium (GWP)", "content": "GWP = premium of policies that started in the period, excluding cancelled policies. "
      "This sample reports written premium, not earned premium."},
     {"title": "Claims incurred and loss ratio", "content": "Claims incurred = paid amount + reserve amount of claims that were not rejected. "
      "Loss ratio = claims incurred / GWP for the same product line (simplified: written, not earned premium). Health claims have risen since May 2026."},
     {"title": "Combined ratio", "content": "Combined ratio = (claims incurred + commission + operating expense) / GWP. Above 100% means an underwriting loss."},
     {"title": "Open claims ageing", "content": "Open claims are aged by days since they were reported, as of 31 October 2026; their reserve is the amount still expected to be paid."}],
    [("What is gross written premium by month?",
      "SELECT DATE_TRUNC('month', start_date) AS month, ROUND(SUM(premium), 2) AS gross_written_premium, COUNT(*) AS policies\n"
      "FROM policies\nWHERE status <> 'Cancelled'\nGROUP BY 1\nORDER BY 1"),
     ("What is gross written premium by channel?",
      "SELECT channel, ROUND(SUM(premium), 2) AS gross_written_premium, COUNT(*) AS policies\nFROM policies\nWHERE status <> 'Cancelled'\n"
      "GROUP BY 1\nORDER BY gross_written_premium DESC"),
     ("What are claims incurred by product line?",
      "SELECT product_line, COUNT(*) AS claims, ROUND(SUM(paid_amount + reserve_amount), 2) AS claims_incurred\nFROM claims\nWHERE status <> 'Rejected'\n"
      "GROUP BY 1\nORDER BY claims_incurred DESC"),
     ("What is the loss ratio by product line?",
      "WITH p AS (SELECT product_line, SUM(premium) AS gwp FROM policies WHERE status <> 'Cancelled' GROUP BY 1),\n"
      "     c AS (SELECT product_line, SUM(paid_amount + reserve_amount) AS incurred FROM claims WHERE status <> 'Rejected' GROUP BY 1)\n"
      "SELECT p.product_line, ROUND(p.gwp, 2) AS gross_written_premium, ROUND(COALESCE(c.incurred, 0), 2) AS claims_incurred,\n"
      "       ROUND(100 * COALESCE(c.incurred, 0) / p.gwp, 1) AS loss_ratio_pct\nFROM p\nLEFT JOIN c ON c.product_line = p.product_line\nORDER BY loss_ratio_pct DESC"),
     ("How old are the open claims?",
      f"WITH o AS (SELECT reserve_amount, DATE_DIFF('day', reported_date, {AS_OF}) AS age_days FROM claims WHERE status = 'Open')\n"
      "SELECT CASE WHEN age_days <= 30 THEN '0-30 days' WHEN age_days <= 60 THEN '31-60 days' WHEN age_days <= 90 THEN '61-90 days' ELSE 'Over 90 days' END AS claim_age,\n"
      "       COUNT(*) AS open_claims, ROUND(SUM(reserve_amount), 2) AS open_reserve\nFROM o\nGROUP BY 1\nORDER BY MIN(age_days)"),
     ("Which agents wrote the most premium?",
      "SELECT a.agent_name, a.channel, a.branch, ROUND(SUM(p.premium), 2) AS gross_written_premium, COUNT(*) AS policies\n"
      "FROM policies p\nJOIN agents a ON a.agent_id = p.agent_id\nWHERE p.status <> 'Cancelled'\nGROUP BY 1, 2, 3\nORDER BY gross_written_premium DESC\nLIMIT 10"),
     ("What is the combined ratio by product line?",
      "WITH p AS (SELECT product_line, SUM(premium) AS gwp FROM policies WHERE status <> 'Cancelled' GROUP BY 1),\n"
      "     c AS (SELECT product_line, SUM(paid_amount + reserve_amount) AS incurred FROM claims WHERE status <> 'Rejected' GROUP BY 1),\n"
      "     e AS (SELECT product_line, SUM(commission + operating_expense) AS expenses FROM expenses GROUP BY 1)\n"
      "SELECT p.product_line, ROUND(100 * COALESCE(c.incurred, 0) / p.gwp, 1) AS loss_ratio_pct, ROUND(100 * COALESCE(e.expenses, 0) / p.gwp, 1) AS expense_ratio_pct,\n"
      "       ROUND(100 * (COALESCE(c.incurred, 0) + COALESCE(e.expenses, 0)) / p.gwp, 1) AS combined_ratio_pct\n"
      "FROM p\nLEFT JOIN c ON c.product_line = p.product_line\nLEFT JOIN e ON e.product_line = p.product_line\nORDER BY combined_ratio_pct DESC"),
     ("What share of policies were renewals each month?",
      "SELECT DATE_TRUNC('month', start_date) AS month, COUNT(*) AS policies,\n       ROUND(100.0 * SUM(CASE WHEN is_renewal = 'Yes' THEN 1 ELSE 0 END) / COUNT(*), 1) AS renewal_share_pct\n"
      "FROM policies\nWHERE status <> 'Cancelled'\nGROUP BY 1\nORDER BY 1"),
     ("What is the average claim settlement time by product line?",
      "SELECT product_line, COUNT(*) AS settled_claims, ROUND(AVG(DATE_DIFF('day', reported_date, settled_date)), 1) AS avg_settlement_days\n"
      "FROM claims\nWHERE status = 'Settled'\nGROUP BY 1\nORDER BY avg_settlement_days DESC")],
    ["What is gross written premium by month?", "What is gross written premium by channel?", "What are claims incurred by product line?",
     "What is the loss ratio by product line?", "How old are the open claims?", "Which agents wrote the most premium?"],
    [{"key": "gross_written_premium", "name": "Gross written premium", "unit": "currency", "aggregation": "additive",
      "formula": "Premium of policies starting in the period, excluding cancelled policies.", "sql_expression": "SUM(policies.premium) where status <> 'Cancelled'",
      "columns": ["gross_written_premium", "gwp"], "source_fields": ["policies.premium", "policies.status"], "grain": "policy", "date_basis": "policy start date",
      "exclusions": "Cancelled policies.", "assumptions": [{"text": "Should the report use earned premium instead of written premium?", "status": "open"}], "owner": "Finance"},
     {"key": "claims_incurred", "name": "Claims incurred", "unit": "currency", "aggregation": "additive",
      "formula": "Paid amount plus reserve of claims that were not rejected.", "sql_expression": "SUM(claims.paid_amount + claims.reserve_amount) where status <> 'Rejected'",
      "columns": ["claims_incurred"], "source_fields": ["claims.paid_amount", "claims.reserve_amount", "claims.status"], "grain": "claim",
      "date_basis": "loss date", "exclusions": "Rejected claims.", "assumptions": [{"text": "IBNR (incurred but not reported) is not included.", "status": "open"}],
      "owner": "Claims"},
     {"key": "loss_ratio_pct", "name": "Loss ratio %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x claims incurred / gross written premium, as totals for the same product line.",
      "sql_expression": "100 * SUM(paid_amount + reserve_amount) / SUM(premium)", "columns": ["loss_ratio_pct"],
      "source_fields": ["claims.paid_amount", "claims.reserve_amount", "policies.premium"], "grain": "product line", "date_basis": "",
      "exclusions": "", "assumptions": [], "owner": "Finance"},
     {"key": "combined_ratio_pct", "name": "Combined ratio %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x (claims incurred + commission + operating expense) / gross written premium.",
      "sql_expression": "100 * (claims incurred + SUM(commission + operating_expense)) / SUM(premium)", "columns": ["combined_ratio_pct"],
      "source_fields": ["expenses.commission", "expenses.operating_expense", "policies.premium"], "grain": "product line", "date_basis": "",
      "exclusions": "", "assumptions": [], "owner": "Finance"},
     {"key": "open_reserve", "name": "Open claims reserve", "unit": "currency", "aggregation": "semi_additive",
      "formula": "Reserve held on open claims as of 31 Oct 2026. A balance: never added across dates.", "sql_expression": "SUM(claims.reserve_amount) where status = 'Open'",
      "columns": ["open_reserve"], "source_fields": ["claims.reserve_amount", "claims.status"], "grain": "claim", "date_basis": "as-of date",
      "exclusions": "", "assumptions": [], "owner": "Claims"}],
    {"title": "Underwriting review", "audience": "CFO"})

# ---- logistics -----------------------------------------------------------------------------------------------------------
LOG = spec(
    "logistics", "Sample: Logistics", "logistics",
    "Illustrative, invented data: a road-freight company in India - 60 vehicles on 12 lanes, daily shipments with promised and actual "
    "delivery dates, trip costs, customers and invoices, April 2025 to October 2026, amounts in Indian rupees.",
    """customers: one row per shipper. customer_id (key), customer_name, industry, region, payment_terms_days.
vehicles: one row per vehicle. vehicle_id (key), vehicle_type, capacity_tonnes, ownership (Own or Hired), home_depot.
shipments: one row per shipment (a trip). shipment_id (key), booking_date, customer_id (-> customers), vehicle_id (-> vehicles), origin, destination, lane (origin-destination), distance_km, weight_tonnes, promised_date, delivered_date (blank until delivered), status (Delivered, In transit or Cancelled), freight_revenue (INR, before GST), fuel_cost, toll_cost, driver_cost.
invoices: one row per delivered shipment. invoice_no (key), shipment_id (-> shipments), customer_id, invoice_date (= delivery date), due_date, amount, paid_amount (as of 31 Oct 2026), paid_date.""",
    [{"title": "On-time delivery", "content": "A delivered shipment is on time when delivered_date <= promised_date. On-time % = on-time deliveries / "
      "delivered shipments. The Delhi-Kolkata and Kolkata-Guwahati lanes run late in the monsoon (July-September)."},
     {"title": "Fleet utilisation", "content": "Utilisation % = total weight carried / total capacity of the vehicles used, over delivered and in-transit shipments."},
     {"title": "Trip cost and margin", "content": "Trip cost = fuel + toll + driver cost. Trip margin = freight revenue - trip cost. Cost per km = trip cost / "
      "distance. Diesel prices rose from March 2026."},
     {"title": "Receivables", "content": "Outstanding = invoice amount - paid amount as of 31 October 2026; days overdue from the due date."}],
    [("How many shipments and how much freight revenue each month?",
      "SELECT DATE_TRUNC('month', booking_date) AS month, COUNT(*) AS shipments, ROUND(SUM(freight_revenue), 2) AS freight_revenue\n"
      "FROM shipments\nWHERE status <> 'Cancelled'\nGROUP BY 1\nORDER BY 1"),
     ("What is on-time delivery % by lane?",
      "SELECT lane, COUNT(*) AS delivered_shipments,\n       ROUND(100.0 * SUM(CASE WHEN delivered_date <= promised_date THEN 1 ELSE 0 END) / COUNT(*), 1) AS on_time_pct\n"
      "FROM shipments\nWHERE status = 'Delivered'\nGROUP BY 1\nORDER BY on_time_pct"),
     ("What is fleet utilisation by vehicle type?",
      "SELECT v.vehicle_type, COUNT(*) AS shipments, ROUND(100.0 * SUM(s.weight_tonnes) / SUM(v.capacity_tonnes), 1) AS utilisation_pct\n"
      "FROM shipments s\nJOIN vehicles v ON v.vehicle_id = s.vehicle_id\nWHERE s.status <> 'Cancelled'\nGROUP BY 1\nORDER BY utilisation_pct DESC"),
     ("What is the cost per km by vehicle type?",
      "SELECT v.vehicle_type, ROUND(SUM(s.fuel_cost + s.toll_cost + s.driver_cost), 2) AS trip_cost, SUM(s.distance_km) AS distance_km,\n"
      "       ROUND(SUM(s.fuel_cost + s.toll_cost + s.driver_cost) / SUM(s.distance_km), 2) AS cost_per_km\n"
      "FROM shipments s\nJOIN vehicles v ON v.vehicle_id = s.vehicle_id\nWHERE s.status <> 'Cancelled'\nGROUP BY 1\nORDER BY cost_per_km DESC"),
     ("Which customers bring the highest trip margin?",
      "SELECT c.customer_name, c.industry, ROUND(SUM(s.freight_revenue), 2) AS freight_revenue,\n"
      "       ROUND(SUM(s.freight_revenue - s.fuel_cost - s.toll_cost - s.driver_cost), 2) AS trip_margin,\n"
      "       ROUND(100 * SUM(s.freight_revenue - s.fuel_cost - s.toll_cost - s.driver_cost) / SUM(s.freight_revenue), 1) AS margin_pct\n"
      "FROM shipments s\nJOIN customers c ON c.customer_id = s.customer_id\nWHERE s.status <> 'Cancelled'\nGROUP BY 1, 2\nORDER BY trip_margin DESC\nLIMIT 10"),
     ("What is outstanding receivables by ageing bucket?",
      ageing("i.amount - i.paid_amount", f"FROM invoices i WHERE i.invoice_date <= {AS_OF}", f"DATE_DIFF('day', i.due_date, {AS_OF})")),
     ("Which lanes carry the most tonnage?",
      "SELECT lane, ROUND(SUM(weight_tonnes), 1) AS tonnes, COUNT(*) AS shipments\nFROM shipments\nWHERE status <> 'Cancelled'\nGROUP BY 1\nORDER BY tonnes DESC"),
     ("How many shipments are in transit?",
      "SELECT COUNT(*) AS shipments_in_transit, ROUND(SUM(freight_revenue), 2) AS freight_revenue\nFROM shipments\nWHERE status = 'In transit'"),
     ("What is the monthly fuel cost per km?",
      "SELECT DATE_TRUNC('month', booking_date) AS month, ROUND(SUM(fuel_cost) / SUM(distance_km), 2) AS fuel_cost_per_km\n"
      "FROM shipments\nWHERE status <> 'Cancelled'\nGROUP BY 1\nORDER BY 1")],
    ["How many shipments and how much freight revenue each month?", "What is on-time delivery % by lane?", "What is fleet utilisation by vehicle type?",
     "What is the cost per km by vehicle type?", "Which customers bring the highest trip margin?", "What is outstanding receivables by ageing bucket?"],
    [{"key": "freight_revenue", "name": "Freight revenue", "unit": "currency", "aggregation": "additive", "formula": "Freight charged on shipments that were not cancelled, before GST.",
      "sql_expression": "SUM(shipments.freight_revenue) where status <> 'Cancelled'", "columns": ["freight_revenue"], "source_fields": ["shipments.freight_revenue"],
      "grain": "shipment", "date_basis": "booking date", "exclusions": "Cancelled shipments.", "assumptions": [], "owner": "Finance"},
     {"key": "on_time_pct", "name": "On-time delivery %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x deliveries on or before the promised date / delivered shipments.", "sql_expression": "100.0 * SUM(CASE WHEN delivered_date <= promised_date THEN 1 ELSE 0 END) / COUNT(*)",
      "columns": ["on_time_pct"], "source_fields": ["shipments.delivered_date", "shipments.promised_date"], "grain": "shipment", "date_basis": "booking date",
      "exclusions": "Shipments not yet delivered.", "assumptions": [{"text": "Should a delivery a few hours late count as late?", "status": "open"}], "owner": "Operations"},
     {"key": "utilisation_pct", "name": "Fleet utilisation %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x weight carried / capacity of the vehicles used, as totals.", "sql_expression": "100.0 * SUM(weight_tonnes) / SUM(capacity_tonnes)",
      "columns": ["utilisation_pct"], "source_fields": ["shipments.weight_tonnes", "vehicles.capacity_tonnes"], "grain": "shipment", "date_basis": "booking date",
      "exclusions": "", "assumptions": [{"text": "Empty return trips are not recorded, so utilisation is of loaded trips only.", "status": "open"}], "owner": "Operations"},
     {"key": "cost_per_km", "name": "Cost per km", "unit": "currency", "aggregation": "ratio", "formula": "(Fuel + toll + driver cost) / distance, as totals.",
      "sql_expression": "SUM(fuel_cost + toll_cost + driver_cost) / SUM(distance_km)", "columns": ["cost_per_km", "fuel_cost_per_km"],
      "source_fields": ["shipments.fuel_cost", "shipments.toll_cost", "shipments.driver_cost", "shipments.distance_km"], "grain": "shipment",
      "date_basis": "booking date", "exclusions": "Depreciation and maintenance are not trip costs here.", "assumptions": [], "owner": "Finance"},
     receivables_measure()],
    {"title": "Logistics operations review", "audience": "Operations leader"})

# ---- SaaS ----------------------------------------------------------------------------------------------------------------
SAAS = spec(
    "saas", "Sample: SaaS", "saas",
    "Illustrative, invented data: a B2B software company in India - trials, customers on Starter, Growth and Enterprise plans, month-end "
    "MRR snapshots, monthly product usage and invoices, April 2025 to October 2026, amounts in Indian rupees.",
    """customers: one row per paying customer. customer_id (key), company_name, segment (SMB, Mid-market, Enterprise), region, customer_since (date of conversion), acquisition_source.
trials: one row per free trial. trial_id (key), signup_date, source (Organic search, Paid ads, Referral, Partner, Webinar), converted (Yes/No), converted_date, customer_id (-> customers, when converted).
mrr_snapshots: one row per active customer at each month-end. snapshot_date (month-end), customer_id (-> customers), plan (Starter, Growth, Enterprise), mrr (monthly recurring revenue, INR), seats. A customer missing from a month-end had churned.
usage_monthly: one row per customer and month. month (first day), customer_id, active_users, sessions.
invoices: one row per monthly invoice. invoice_no (key), customer_id, invoice_date, due_date, amount, paid_amount (as of 31 Oct 2026), paid_date.""",
    [{"title": "MRR", "content": "MRR = the sum of mrr in the month-end snapshot. It is a balance at a date: MRR of different months is never added up; "
      "compare months instead. ARR = 12 x MRR."},
     {"title": "Churn", "content": "A customer churned in a month when they are in the previous month-end snapshot and not in this one. Churned MRR = their MRR "
      "at the previous month-end. Starter-plan churn has risen since May 2026."},
     {"title": "Trial conversion", "content": "Conversion rate = converted trials / trials started, by signup date. Trials take 14 days."},
     {"title": "Receivables", "content": "Outstanding = invoice amount - paid amount as of 31 October 2026; invoices are due 15 days after the invoice date."}],
    [("What is MRR by month?",
      "SELECT snapshot_date AS month_end, ROUND(SUM(mrr), 2) AS mrr, COUNT(*) AS paying_customers\nFROM mrr_snapshots\nGROUP BY 1\nORDER BY 1"),
     ("What is MRR by plan in the latest month?",
      "SELECT plan, ROUND(SUM(mrr), 2) AS mrr, COUNT(*) AS customers, SUM(seats) AS seats\nFROM mrr_snapshots\n"
      "WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM mrr_snapshots)\nGROUP BY 1\nORDER BY mrr DESC"),
     ("How many customers churned each month?",
      "SELECT cur.snapshot_date AS month_end, COUNT(*) AS churned_customers, ROUND(SUM(prev.mrr), 2) AS churned_mrr\n"
      "FROM (SELECT DISTINCT snapshot_date FROM mrr_snapshots) cur\n"
      "JOIN mrr_snapshots prev ON prev.snapshot_date = LAST_DAY(cur.snapshot_date - INTERVAL 1 MONTH)\n"
      "WHERE NOT EXISTS (SELECT 1 FROM mrr_snapshots x WHERE x.snapshot_date = cur.snapshot_date AND x.customer_id = prev.customer_id)\n"
      "GROUP BY 1\nORDER BY 1"),
     ("What is the trial conversion rate by source?",
      "SELECT source, COUNT(*) AS trials, SUM(CASE WHEN converted = 'Yes' THEN 1 ELSE 0 END) AS conversions,\n"
      "       ROUND(100.0 * SUM(CASE WHEN converted = 'Yes' THEN 1 ELSE 0 END) / COUNT(*), 1) AS conversion_rate_pct\n"
      "FROM trials\nGROUP BY 1\nORDER BY conversion_rate_pct DESC"),
     ("How many active users each month?",
      "SELECT month, SUM(active_users) AS active_users, SUM(sessions) AS sessions\nFROM usage_monthly\nGROUP BY 1\nORDER BY 1"),
     ("What is outstanding invoices by ageing bucket?",
      ageing("i.amount - i.paid_amount", f"FROM invoices i WHERE i.invoice_date <= {AS_OF}", f"DATE_DIFF('day', i.due_date, {AS_OF})")),
     ("Which customers have the highest MRR?",
      "SELECT c.company_name, c.segment, s.plan, s.mrr, s.seats\nFROM mrr_snapshots s\nJOIN customers c ON c.customer_id = s.customer_id\n"
      "WHERE s.snapshot_date = (SELECT MAX(snapshot_date) FROM mrr_snapshots)\nORDER BY s.mrr DESC\nLIMIT 10"),
     ("What is MRR by segment in the latest month?",
      "SELECT c.segment, ROUND(SUM(s.mrr), 2) AS mrr, COUNT(*) AS customers\nFROM mrr_snapshots s\nJOIN customers c ON c.customer_id = s.customer_id\n"
      "WHERE s.snapshot_date = (SELECT MAX(snapshot_date) FROM mrr_snapshots)\nGROUP BY 1\nORDER BY mrr DESC"),
     ("What is the average revenue per customer each month?",
      "SELECT snapshot_date AS month_end, ROUND(SUM(mrr) / COUNT(*), 2) AS arpa\nFROM mrr_snapshots\nGROUP BY 1\nORDER BY 1")],
    ["What is MRR by month?", "What is MRR by plan in the latest month?", "How many customers churned each month?", "What is the trial conversion rate by source?",
     "How many active users each month?", "What is outstanding invoices by ageing bucket?"],
    [{"key": "mrr", "name": "MRR (monthly recurring revenue)", "unit": "currency", "aggregation": "semi_additive",
      "formula": "Sum of mrr in a month-end snapshot. A balance at a date: add across customers or plans, never across months.",
      "sql_expression": "SUM(mrr_snapshots.mrr) for one snapshot_date", "columns": ["mrr"], "source_fields": ["mrr_snapshots.mrr", "mrr_snapshots.snapshot_date"],
      "grain": "customer month-end", "date_basis": "snapshot date", "exclusions": "One-off fees.",
      "assumptions": [{"text": "Are discounts already netted off MRR?", "status": "open"}], "owner": "Finance"},
     {"key": "churned_mrr", "name": "Churned MRR", "unit": "currency", "aggregation": "additive",
      "formula": "MRR at the previous month-end of customers missing from this month-end.", "sql_expression": "SUM(prev.mrr) of customers not in the current snapshot",
      "columns": ["churned_mrr"], "source_fields": ["mrr_snapshots.mrr", "mrr_snapshots.customer_id"], "grain": "customer month", "date_basis": "snapshot date",
      "exclusions": "Downgrades (contraction) are not churn.", "assumptions": [], "owner": "Finance"},
     {"key": "conversion_rate_pct", "name": "Trial conversion rate %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x converted trials / trials started.", "sql_expression": "100.0 * SUM(CASE WHEN converted = 'Yes' THEN 1 ELSE 0 END) / COUNT(*)",
      "columns": ["conversion_rate_pct"], "source_fields": ["trials.converted"], "grain": "trial", "date_basis": "signup date", "exclusions": "",
      "assumptions": [], "owner": "Marketing"},
     {"key": "active_users", "name": "Active users", "unit": "quantity", "aggregation": "semi_additive",
      "formula": "People who used the product in the month. Not added across months (the same person is active in many months).",
      "sql_expression": "SUM(usage_monthly.active_users) for one month", "columns": ["active_users"], "source_fields": ["usage_monthly.active_users"],
      "grain": "customer month", "date_basis": "month", "exclusions": "", "assumptions": [], "owner": "Product"},
     receivables_measure()],
    {"title": "SaaS business review", "audience": "CEO"})

# ---- healthcare ----------------------------------------------------------------------------------------------------------
OCC = ("WITH d AS (SELECT a.department_id,\n                  SUM(GREATEST(0, DATE_DIFF('day', GREATEST(a.admit_date, DATE '2026-10-01'),\n"
       "                                            LEAST(COALESCE(a.discharge_date, DATE '2026-11-01'), DATE '2026-11-01')))) AS patient_days\n"
       "           FROM admissions a GROUP BY 1)\n"
       "SELECT p.department_name, p.beds, COALESCE(d.patient_days, 0) AS patient_days_oct_2026,\n"
       "       ROUND(100.0 * COALESCE(d.patient_days, 0) / (p.beds * 31), 1) AS occupancy_pct\n"
       "FROM departments p\nLEFT JOIN d ON d.department_id = p.department_id\nORDER BY occupancy_pct DESC")
HC = spec(
    "healthcare", "Sample: Healthcare", "healthcare",
    "Illustrative, invented data: a multi-speciality hospital in India - eight departments with 260 beds, admissions and discharges, daily "
    "outpatient visits and insurance (TPA) claims, April 2025 to October 2026, amounts in Indian rupees.",
    """departments: one row per department. department_id (key), department_name, beds.
admissions: one row per inpatient admission. admission_id (key), admit_date, discharge_date (blank while still admitted), department_id (-> departments), payer_type (Cash, Insurance (TPA), Government scheme, Corporate), payer_name (the TPA, for insurance), bill_amount (INR), readmitted_within_30_days (Yes/No), status (Admitted or Discharged).
opd_visits: one row per department and day. visit_date, department_id (-> departments), visits (outpatient consultations), revenue (INR).
tpa_claims: one row per insurance claim of a discharged patient. claim_id (key), admission_id (-> admissions), payer_name, submitted_date, claim_amount, approved_amount, settled_amount, status (Settled, Pending or Denied), settled_date.""",
    [{"title": "Bed occupancy", "content": "Occupancy % = patient days / (beds x days). A patient day is counted for each midnight in hospital: admit date "
      "counts, discharge date does not. The sample's occupancy question uses October 2026."},
     {"title": "Average length of stay (ALOS)", "content": "ALOS = average days from admission to discharge, for discharged patients only."},
     {"title": "Readmissions", "content": "Readmission rate = admissions with readmitted_within_30_days = Yes / admissions, by the department of the first stay."},
     {"title": "TPA claims", "content": "Pending claims are aged by days since submission as of 31 October 2026. Denied claims are billed to the patient separately "
      "(not in this sample)."}],
    [("How many admissions each month?",
      "SELECT DATE_TRUNC('month', admit_date) AS month, COUNT(*) AS admissions\nFROM admissions\nGROUP BY 1\nORDER BY 1"),
     ("What was bed occupancy by department in October 2026?", OCC),
     ("What is the average length of stay by department?",
      "SELECT p.department_name, COUNT(*) AS discharges, ROUND(AVG(DATE_DIFF('day', a.admit_date, a.discharge_date)), 2) AS alos_days\n"
      "FROM admissions a\nJOIN departments p ON p.department_id = a.department_id\nWHERE a.status = 'Discharged'\nGROUP BY 1\nORDER BY alos_days DESC"),
     ("What is the 30-day readmission rate by department?",
      "SELECT p.department_name, COUNT(*) AS admissions,\n       ROUND(100.0 * SUM(CASE WHEN a.readmitted_within_30_days = 'Yes' THEN 1 ELSE 0 END) / COUNT(*), 1) AS readmission_rate_pct\n"
      "FROM admissions a\nJOIN departments p ON p.department_id = a.department_id\nGROUP BY 1\nORDER BY readmission_rate_pct DESC"),
     ("What is inpatient revenue by payer type?",
      "SELECT payer_type, ROUND(SUM(bill_amount), 2) AS revenue, COUNT(*) AS admissions\nFROM admissions\nGROUP BY 1\nORDER BY revenue DESC"),
     ("What is pending TPA claims by ageing bucket?",
      f"WITH p AS (SELECT claim_amount, DATE_DIFF('day', submitted_date, {AS_OF}) AS age_days FROM tpa_claims WHERE status = 'Pending')\n"
      "SELECT CASE WHEN age_days <= 30 THEN '0-30 days' WHEN age_days <= 60 THEN '31-60 days' WHEN age_days <= 90 THEN '61-90 days' ELSE 'Over 90 days' END AS claim_age,\n"
      "       COUNT(*) AS pending_claims, ROUND(SUM(claim_amount), 2) AS pending_amount\nFROM p\nGROUP BY 1\nORDER BY MIN(age_days)"),
     ("Which TPAs have the most pending claims?",
      "SELECT payer_name, COUNT(*) AS pending_claims, ROUND(SUM(claim_amount), 2) AS pending_amount\nFROM tpa_claims\nWHERE status = 'Pending'\n"
      "GROUP BY 1\nORDER BY pending_amount DESC"),
     ("What is outpatient revenue by department?",
      "SELECT p.department_name, SUM(o.visits) AS visits, ROUND(SUM(o.revenue), 2) AS revenue\nFROM opd_visits o\nJOIN departments p ON p.department_id = o.department_id\n"
      "GROUP BY 1\nORDER BY revenue DESC"),
     ("What is the claim denial rate by TPA?",
      "SELECT payer_name, COUNT(*) AS claims, ROUND(100.0 * SUM(CASE WHEN status = 'Denied' THEN 1 ELSE 0 END) / COUNT(*), 1) AS denial_rate_pct\n"
      "FROM tpa_claims\nGROUP BY 1\nORDER BY denial_rate_pct DESC")],
    ["How many admissions each month?", "What was bed occupancy by department in October 2026?", "What is the average length of stay by department?",
     "What is the 30-day readmission rate by department?", "What is inpatient revenue by payer type?", "What is pending TPA claims by ageing bucket?"],
    [{"key": "admissions", "name": "Admissions", "unit": "quantity", "aggregation": "additive", "formula": "Inpatient admissions by admit date.",
      "sql_expression": "COUNT(*) FROM admissions", "columns": ["admissions"], "source_fields": ["admissions.admission_id"], "grain": "admission",
      "date_basis": "admit date", "exclusions": "Day-care procedures are not admissions here.", "assumptions": [], "owner": "Operations"},
     {"key": "occupancy_pct", "name": "Bed occupancy %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x patient days / (beds x days in the period). Admit day counts, discharge day does not.", "sql_expression": "100.0 * patient days / (beds * days)",
      "columns": ["occupancy_pct"], "source_fields": ["admissions.admit_date", "admissions.discharge_date", "departments.beds"], "grain": "department",
      "date_basis": "calendar day", "exclusions": "", "assumptions": [{"text": "Are ICU beds counted with their department or separately?", "status": "open"}], "owner": "Operations"},
     {"key": "alos_days", "name": "Average length of stay (days)", "unit": "days", "aggregation": "ratio",
      "formula": "Total days from admission to discharge / discharges.", "sql_expression": "AVG(DATE_DIFF('day', admit_date, discharge_date))", "columns": ["alos_days"],
      "source_fields": ["admissions.admit_date", "admissions.discharge_date"], "grain": "admission", "date_basis": "discharge date",
      "exclusions": "Patients still admitted.", "assumptions": [], "owner": "Operations"},
     {"key": "readmission_rate_pct", "name": "30-day readmission rate %", "unit": "percentage", "aggregation": "ratio",
      "formula": "100 x admissions readmitted within 30 days / admissions.", "sql_expression": "100.0 * SUM(CASE WHEN readmitted_within_30_days = 'Yes' THEN 1 ELSE 0 END) / COUNT(*)",
      "columns": ["readmission_rate_pct"], "source_fields": ["admissions.readmitted_within_30_days"], "grain": "admission", "date_basis": "admit date",
      "exclusions": "", "assumptions": [{"text": "Planned readmissions (e.g. chemotherapy cycles) are counted too.", "status": "open"}], "owner": "Quality"},
     {"key": "revenue", "name": "Inpatient revenue", "unit": "currency", "aggregation": "additive", "formula": "Bill amounts of admissions.",
      "sql_expression": "SUM(admissions.bill_amount)", "columns": ["revenue"], "source_fields": ["admissions.bill_amount"], "grain": "admission",
      "date_basis": "admit date", "exclusions": "", "assumptions": [{"text": "Bills are recognised on admission in this sample, not on discharge.", "status": "open"}], "owner": "Finance"},
     {"key": "pending_amount", "name": "Pending TPA claims", "unit": "currency", "aggregation": "semi_additive",
      "formula": "Claim amounts still pending with insurers as of 31 Oct 2026.", "sql_expression": "SUM(tpa_claims.claim_amount) where status = 'Pending'",
      "columns": ["pending_amount"], "source_fields": ["tpa_claims.claim_amount", "tpa_claims.status"], "grain": "claim", "date_basis": "as-of date",
      "exclusions": "", "assumptions": [], "owner": "Finance"}],
    {"title": "Hospital performance review", "audience": "CEO"})

ALL = {"manufacturing": MFG, "insurance": INS, "logistics": LOG, "saas": SAAS, "healthcare": HC}

if __name__ == "__main__":
    for key, s in ALL.items():
        (BASE / f"{key}_training.json").write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
        print("written", key, len(s["examples"]), "examples")
