"""Adds example data for the extra classes of the "CUSTOM APQC PCF - Consumer Products (8.0)" ontology to the APQC data file.

    python tools/build_apqc_extended.py

Reads samples/apqc/apqc-pcf-consumer-products.sqlite (APQC's levels plus the example tables) and writes
samples/apqc/apqc-pcf-consumer-products-custom.sqlite with one more table per extra class (business_domain, stakeholder,
journey, business_flow, value_driver, outcome, shift, client_problem, problem_cause, evidence and the controlled lists),
foreign keys named so that "Suggest" on the Knowledge graph tab maps them. Every added row is an invented example.
"""
import random
import shutil
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "samples" / "apqc" / "apqc-pcf-consumer-products.sqlite"
OUT = ROOT / "samples" / "apqc" / "apqc-pcf-consumer-products-custom.sqlite"
rnd = random.Random(8)


def main():
    shutil.copy(SRC, OUT)
    db = sqlite3.connect(OUT)
    ex = lambda sql, v=(): db.execute(sql, v).lastrowid
    lst = lambda table, names: [ex(f"INSERT INTO {table} (name) VALUES (?)", (n,)) for n in names]
    procs = [r[0] for r in db.execute("SELECT pcf_id FROM process ORDER BY pcf_id")]
    pick = lambda: rnd.choice(procs)
    stages = [r[0] for r in db.execute("SELECT id FROM value_chain_stage ORDER BY id")]
    delivs = [r[0] for r in db.execute("SELECT id FROM deliverable")]
    measures = [r[0] for r in db.execute("SELECT id FROM measure")]
    systems = [r[0] for r in db.execute("SELECT id FROM system")]

    # controlled lists ------------------------------------------------------------------------------------
    for t in ("business_domain", "stakeholder_type", "outcome_type", "shift_category", "evidence_type", "system_lifecycle_status", "measure_unit"):
        db.execute(f"CREATE TABLE {t} (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
    domain = lst("business_domain", ["Consumer products manufacturing", "Direct to consumer selling"])
    stype = dict(zip(["Consumer", "Retailer", "Distributor", "Supplier", "Regulator", "Investor", "Employee"],
                     lst("stakeholder_type", ["Consumer", "Retailer", "Distributor", "Supplier", "Regulator", "Investor", "Employee"])))
    otype = lst("outcome_type", ["Financial", "Customer", "Operational", "Risk", "People"])
    scat = lst("shift_category", ["Market", "Consumer", "Channel", "Technology", "Operating model"])
    etype = lst("evidence_type", ["Interview", "Report", "System data", "Benchmark", "Survey"])
    status = dict(zip(["Live", "Being replaced", "Planned", "Retired"], lst("system_lifecycle_status", ["Live", "Being replaced", "Planned", "Retired"])))
    unit = dict(zip(["percent", "days", "currency", "count", "ratio"], lst("measure_unit", ["percent", "days", "currency", "count", "ratio"])))

    # columns added to the tables that exist ----------------------------------------------------------------
    db.execute("ALTER TABLE process_category ADD COLUMN process_framework_id INTEGER REFERENCES process_framework(id)")
    db.execute("UPDATE process_category SET process_framework_id = (SELECT MIN(id) FROM process_framework)")
    db.execute("ALTER TABLE value_chain_stage ADD COLUMN business_domain_id INTEGER REFERENCES business_domain(id)")
    db.execute("UPDATE value_chain_stage SET business_domain_id = ?", (domain[0],))
    stages += [ex("INSERT INTO value_chain_stage (name, sequence, business_domain_id) VALUES (?,?,?)", (n, i + 1, domain[1]))
               for i, n in enumerate(["Reach the shopper online", "Fulfil and deliver to the home"])]
    db.execute("ALTER TABLE system ADD COLUMN system_lifecycle_status_id INTEGER REFERENCES system_lifecycle_status(id)")
    for n, i in status.items():
        db.execute("UPDATE system SET system_lifecycle_status_id = ? WHERE lifecycle_status = ?", (i, n))
    db.execute("ALTER TABLE measure ADD COLUMN measure_unit_id INTEGER REFERENCES measure_unit(id)")
    for n, i in unit.items():
        db.execute("UPDATE measure SET measure_unit_id = ? WHERE unit = ?", (i, n))
    db.execute("ALTER TABLE deliverable RENAME COLUMN produced_by_process_id TO produced_by_id")       # named like the properties produces / uses input
    db.execute("ALTER TABLE deliverable ADD COLUMN used_by_id INTEGER REFERENCES process(pcf_id)")
    for d in delivs:
        db.execute("UPDATE deliverable SET used_by_id = ? WHERE id = ?", (pick(), d))
    for col in ("upstream_process_id", "downstream_process_id"):
        db.execute(f"ALTER TABLE process ADD COLUMN {col} INTEGER REFERENCES process(pcf_id)")
    db.execute("ALTER TABLE process ADD COLUMN affected_system_id INTEGER REFERENCES system(id)")
    for a, b in zip(procs, procs[1:]):                                          # the process before and after it in the framework
        db.execute("UPDATE process SET downstream_process_id = ? WHERE pcf_id = ?", (b, a))
        db.execute("UPDATE process SET upstream_process_id = ? WHERE pcf_id = ?", (a, b))
    for p in procs:
        db.execute("UPDATE process SET affected_system_id = ? WHERE pcf_id = ?", (rnd.choice(systems), p))

    # new tables -------------------------------------------------------------------------------------------------
    db.executescript("""
    CREATE TABLE stakeholder (id INTEGER PRIMARY KEY, name TEXT NOT NULL, stakeholder_type_id INTEGER NOT NULL REFERENCES stakeholder_type(id), process_id INTEGER REFERENCES process(pcf_id));
    CREATE TABLE journey (id INTEGER PRIMARY KEY, name TEXT NOT NULL, business_domain_id INTEGER NOT NULL REFERENCES business_domain(id));
    CREATE TABLE journey_stage (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sequence INTEGER NOT NULL, journey_id INTEGER NOT NULL REFERENCES journey(id));
    CREATE TABLE business_flow (id INTEGER PRIMARY KEY, flow_name TEXT NOT NULL, source_process_id INTEGER NOT NULL REFERENCES process(pcf_id),
                                destination_process_id INTEGER NOT NULL REFERENCES process(pcf_id), deliverable_id INTEGER REFERENCES deliverable(id));
    CREATE TABLE outcome (id INTEGER PRIMARY KEY, name TEXT NOT NULL, outcome_type_id INTEGER NOT NULL REFERENCES outcome_type(id), process_id INTEGER REFERENCES process(pcf_id));
    CREATE TABLE value_driver (id INTEGER PRIMARY KEY, name TEXT NOT NULL, process_id INTEGER REFERENCES process(pcf_id), outcome_id INTEGER REFERENCES outcome(id));
    CREATE TABLE shift (id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT, shift_category_id INTEGER NOT NULL REFERENCES shift_category(id),
                        value_chain_stage_id INTEGER REFERENCES value_chain_stage(id), process_id INTEGER REFERENCES process(pcf_id));
    CREATE TABLE client_problem (id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT, value_chain_stage_id INTEGER REFERENCES value_chain_stage(id));
    CREATE TABLE problem_cause (id INTEGER PRIMARY KEY, name TEXT NOT NULL, description TEXT, client_problem_id INTEGER REFERENCES client_problem(id),
                                value_chain_stage_id INTEGER REFERENCES value_chain_stage(id), process_id INTEGER REFERENCES process(pcf_id), measure_id INTEGER REFERENCES measure(id));
    CREATE TABLE evidence (id INTEGER PRIMARY KEY, name TEXT NOT NULL, value TEXT, evidence_type_id INTEGER NOT NULL REFERENCES evidence_type(id),
                           problem_cause_id INTEGER NOT NULL REFERENCES problem_cause(id));
    """)
    names = {"Consumer": ["Household shopper", "Online shopper", "Loyalty member", "Gift buyer"],
             "Retailer": ["National grocery chain", "Discount retailer", "Online marketplace", "Convenience store group"],
             "Distributor": ["Regional wholesaler", "Cold chain carrier", "Third party logistics provider"],
             "Supplier": ["Packaging supplier", "Ingredient supplier", "Contract manufacturer", "Raw material broker"],
             "Regulator": ["Food safety authority", "Consumer protection agency", "Customs authority"],
             "Investor": ["Pension fund", "Private equity owner"], "Employee": ["Plant operators", "Field sales team", "Category managers"]}
    for t, ns in names.items():
        for n in ns:
            ex("INSERT INTO stakeholder (name, stakeholder_type_id, process_id) VALUES (?,?,?)", (n, stype[t], pick()))
    journeys = {"Shopper finds and buys a product": (0, ["Become aware", "Compare options", "Buy", "Use the product", "Reorder"]),
                "Retailer lists a new item": (0, ["Receive the proposal", "Agree terms", "Set up the item", "First delivery", "Review sales"]),
                "Consumer returns a product": (1, ["Report the problem", "Get a return label", "Send it back", "Receive the refund"]),
                "Supplier is qualified": (0, ["Apply", "Audit the site", "Approve", "First order"])}
    for n, (d, st) in journeys.items():
        j = ex("INSERT INTO journey (name, business_domain_id) VALUES (?,?)", (n, domain[d]))
        for i, s in enumerate(st, 1):
            ex("INSERT INTO journey_stage (name, sequence, journey_id) VALUES (?,?,?)", (s, i, j))
    flows = ["Demand forecast", "Purchase order", "Production schedule", "Delivery note", "Invoice", "Returns authorisation", "Promotion plan", "Quality report", "Stock position", "Payment advice"]
    for i in range(36):
        a, b = rnd.sample(procs, 2)
        ex("INSERT INTO business_flow (flow_name, source_process_id, destination_process_id, deliverable_id) VALUES (?,?,?,?)",
           (f"{flows[i % len(flows)]} {i // len(flows) + 1}", a, b, rnd.choice(delivs)))
    outs = [("Revenue growth", 0), ("Lower cost to serve", 0), ("Higher margin", 0), ("Higher shopper satisfaction", 1), ("Fewer stock outs", 2),
            ("Faster time to market", 2), ("Fewer recalls", 3), ("Compliance with labelling rules", 3), ("Lower staff turnover", 4), ("Safer plants", 4), ("Better on-shelf availability", 1), ("Lower waste", 2)]
    oid = [ex("INSERT INTO outcome (name, outcome_type_id, process_id) VALUES (?,?,?)", (n, otype[t], pick())) for n, t in outs]
    for n in ["Brand strength", "Promotion effectiveness", "Forecast accuracy", "Supplier reliability", "Product quality", "Speed of innovation", "Price realisation", "Channel mix", "Plant utilisation", "Service level"]:
        ex("INSERT INTO value_driver (name, process_id, outcome_id) VALUES (?,?,?)", (n, pick(), rnd.choice(oid)))
    shifts = [("Shift to online grocery", "Shoppers buy more of their basket online.", 1), ("Private label growth", "Retailers expand their own brands.", 0), ("Ingredient price swings", "Commodity prices move faster.", 0),
              ("Direct to consumer brands", "Brands sell without a retailer.", 2), ("Demand sensing tools", "New forecasting technology becomes affordable.", 3), ("Sustainable packaging rules", "New rules on packaging material.", 1),
              ("Shorter product cycles", "Products change more often.", 0), ("Co-manufacturing", "More production is outsourced.", 4), ("Retail media", "Shelf and screen space is sold to brands.", 2), ("Health conscious shoppers", "Demand moves to healthier products.", 1)]
    for n, d, c in shifts:
        ex("INSERT INTO shift (name, description, shift_category_id, value_chain_stage_id, process_id) VALUES (?,?,?,?,?)", (n, d, scat[c], rnd.choice(stages), pick()))
    probs = [("Stock outs on promoted items", "Promoted products are missing from shelves."), ("Rising cost to serve", "The cost of each delivery keeps growing."), ("Slow new product launches", "Launches take longer than planned."),
             ("High returns rate", "Too many products come back."), ("Low forecast accuracy", "Plans differ from what sells."), ("Supplier delivery delays", "Inputs arrive late.")]
    pid = [ex("INSERT INTO client_problem (name, description, value_chain_stage_id) VALUES (?,?,?)", (n, d, rnd.choice(stages))) for n, d in probs]
    causes = ["Promotion plan not shared with supply", "Manual order entry", "No single view of stock", "Late sign off of artwork", "Long approval chain", "Forecast built from last year only",
              "Packaging defects", "Unclear return rules", "Single source supplier", "Weak supplier scorecards", "Batch planning", "Poor master data", "Missed handover between teams", "Limited warehouse capacity"]
    out_procs = [r[0] for r in db.execute("SELECT DISTINCT process_id FROM outcome")]            # causes sit in processes that have outcomes, so the chain can be followed
    cid = [ex("INSERT INTO problem_cause (name, description, client_problem_id, value_chain_stage_id, process_id, measure_id) VALUES (?,?,?,?,?,?)",
              (n, f"{n} may contribute to the problem.", pid[i % len(pid)], rnd.choice(stages), rnd.choice(out_procs), rnd.choice(measures))) for i, n in enumerate(causes)]
    for i in range(24):
        ex("INSERT INTO evidence (name, value, evidence_type_id, problem_cause_id) VALUES (?,?,?,?)",
           (f"Evidence {i + 1}", rnd.choice(["Confirmed in 3 of 5 interviews", "Seen in the last quarter's data", "Below the peer median", "Reported by two regions", "Not seen in the sample"]), rnd.choice(etype), cid[i % len(cid)]))
    db.execute("INSERT INTO notice (text) VALUES (?)", ("The tables added for the extra classes (stakeholders, journeys, flows, drivers, outcomes, shifts, problems, causes, evidence and the controlled lists) hold invented examples, not APQC content.",))
    db.commit()
    db.close()
    print("wrote", OUT)


if __name__ == "__main__":
    main()
