"""Generate the industry samples (illustrative, invented data) - deterministic.

Five fictional Indian businesses, one folder each, amounts in Indian rupees (INR), data from 1 April 2025 to 31 October 2026,
as-of date 31 October 2026. Every name is invented; any resemblance to a real business is coincidental.

    manufacturing/  an auto-components maker: products, machines, daily production, customers, sales orders, invoices, inventory
    insurance/      a general insurer: agents, policies, claims, monthly expenses
    logistics/      a road-freight company: customers, vehicles, shipments, invoices
    saas/           a B2B software company: customers, monthly MRR snapshots, trials, monthly usage, invoices
    healthcare/     a multi-speciality hospital: departments, admissions, daily outpatient visits, insurance (TPA) claims

    python sample_data/generate_industries.py
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

BASE = Path(__file__).parent
START, END = date(2025, 4, 1), date(2026, 10, 31)
AS_OF = END
CITIES = {"North": ["Delhi", "Lucknow", "Jaipur", "Chandigarh"], "South": ["Bengaluru", "Chennai", "Hyderabad", "Kochi"],
          "East": ["Kolkata", "Bhubaneswar", "Patna", "Guwahati"], "West": ["Mumbai", "Pune", "Ahmedabad", "Indore"]}
NAMES = ["Aarav", "Vivaan", "Aditya", "Ishaan", "Kabir", "Ananya", "Diya", "Saanvi", "Meera", "Kavya", "Rohan", "Arjun", "Nikhil",
         "Priya", "Neha", "Rahul", "Sneha", "Vikram", "Pooja", "Amit", "Deepa", "Suresh", "Lakshmi", "Farhan", "Zoya", "Harpreet",
         "Gaurav", "Ritu", "Manish", "Shalini"]
SURNAMES = ["Sharma", "Iyer", "Reddy", "Patel", "Gupta", "Nair", "Mehta", "Rao", "Das", "Singh", "Khan", "Kulkarni", "Banerjee",
            "Menon", "Joshi", "Chopra", "Pillai", "Bose", "Verma", "Shetty"]


def months():
    d = START
    while d <= END:
        yield d
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def month_end(d):
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1) - timedelta(days=1)


def days():
    d = START
    while d <= END:
        yield d
        d += timedelta(days=1)


def write(folder, name, header, rows):
    out = BASE / folder
    out.mkdir(exist_ok=True)
    with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def money(x):
    return round(x, 2)


def growth(d, per_year=0.12):
    return 1 + per_year * ((d - START).days / 365)


def pay(rnd, invoice_date, due, amount, late_share=0.25, unpaid_share=0.025):
    """(paid_amount, paid_date) as of AS_OF: most pay on time, some late, a few not at all; recent invoices may be open."""
    r = rnd.random()
    if r < unpaid_share:
        return 0.0, ""
    paid_on = due + timedelta(days=rnd.randint(-10, 5)) if r > unpaid_share + late_share else due + timedelta(days=rnd.randint(10, 120))
    if paid_on > AS_OF:
        return 0.0, ""
    part = 1.0 if rnd.random() > 0.015 else rnd.choice([0.5, 0.7, 0.9])        # a few short payments stay open
    return money(amount * part), paid_on.isoformat()


# ---- manufacturing -------------------------------------------------------------------------------------------------------
def manufacturing():
    rnd = random.Random(101)
    families = {"Brake systems": (4200, 0.27), "Steering parts": (3100, 0.24), "Engine mounts": (1800, 0.31), "Filters": (650, 0.35),
                "Gaskets and seals": (420, 0.38)}
    products, n = [], 0
    for fam, (price, margin) in families.items():
        for v in range(4):
            n += 1
            p = money(price * rnd.uniform(0.7, 1.4))
            products.append((f"MP{n:03d}", f"{fam.split()[0]} {['Standard', 'Heavy duty', 'Premium', 'Compact'][v]} {chr(65 + v)}{n}", fam,
                             money(p * (1 - margin) * rnd.uniform(0.92, 1.05)), p))
    write("manufacturing", "products", ["sku", "product_name", "product_family", "standard_cost", "list_price"], products)
    lines = {"Line A - Machining": ("Pune", 4), "Line B - Assembly": ("Pune", 3), "Line C - Pressing": ("Chennai", 4), "Line D - Moulding": ("Chennai", 3)}
    machines, m = [], 0
    for line, (plant, count) in lines.items():
        for i in range(count):
            m += 1
            machines.append((f"M{m:02d}", f"{line.split(' - ')[1]} cell {i + 1}", line, plant, rnd.choice([0.9, 1.0, 1.2, 1.5])))
    write("manufacturing", "machines", ["machine_id", "machine_name", "line", "plant", "ideal_units_per_minute"], [x[:5] for x in machines])
    weak = {"M06": 0.12, "M11": 0.09}                          # two machines with chronic downtime
    prod = []
    for d in days():
        if d.weekday() == 6:
            continue
        for mid, _, line, _, rate in machines:
            for shift in ("Day", "Night"):
                if shift == "Night" and rnd.random() < 0.3:
                    continue
                sku = rnd.choice(products)
                planned = 480
                down = int(max(0, rnd.gauss(30, 18)) + (planned * weak.get(mid, 0) * rnd.uniform(0.5, 1.6)))
                down = min(down, planned - 60)
                run = planned - down
                units = int(run * rate * rnd.uniform(0.78, 0.95))
                scrap_rate = 0.018 + (0.02 if sku[2] == "Gaskets and seals" else 0) + (0.012 if d >= date(2026, 6, 1) and line.startswith("Line C") else 0)
                scrapped = int(units * max(0, rnd.gauss(scrap_rate, 0.006)))
                prod.append((d.isoformat(), mid, shift, sku[0], planned, run, down, units, scrapped))
    write("manufacturing", "production", ["production_date", "machine_id", "shift", "sku", "planned_minutes", "run_minutes", "downtime_minutes",
                                          "units_produced", "units_scrapped"], prod)
    segs = {"OEM": (12, 45), "Aftermarket": (22, 30), "Export": (6, 60)}
    customers, c = [], 0
    for seg, (count, terms) in segs.items():
        for _ in range(count):
            c += 1
            region = rnd.choice(list(CITIES))
            name = {"OEM": f"{rnd.choice(['Vega', 'Orion', 'Tejas', 'Prakash', 'Shakti', 'Nova'])} Motors {c}",
                    "Aftermarket": f"{rnd.choice(['Sai', 'Balaji', 'Royal', 'Metro', 'Ganesh'])} Auto Spares {c}",
                    "Export": f"{rnd.choice(['Gulf', 'Lanka', 'Nile', 'Kenya', 'Delta'])} Auto Trading {c}"}[seg]
            customers.append((f"MC{c:03d}", name, seg, region, terms))
    write("manufacturing", "customers", ["customer_id", "customer_name", "segment", "region", "payment_terms_days"], customers)
    orders, invoices, o = [], [], 0
    for mth in months():
        for cust in customers:
            for _ in range(rnd.randint(1, 4 if cust[2] == "OEM" else 2)):
                o += 1
                sku = rnd.choice(products)
                qty = int(rnd.uniform(40, 400) * (3 if cust[2] == "OEM" else 1) * growth(mth))
                price = money(sku[4] * (0.82 if cust[2] == "OEM" else 1.0) * rnd.uniform(0.95, 1.03))
                od = mth + timedelta(days=rnd.randint(0, 27))
                if od > END:
                    continue
                status = "Cancelled" if rnd.random() < 0.03 else ("Open" if od > END - timedelta(days=12) else "Shipped")
                ship = (od + timedelta(days=rnd.randint(2, 10))).isoformat() if status == "Shipped" else ""
                net = money(qty * price)
                orders.append((f"SO{o:05d}", od.isoformat(), cust[0], sku[0], qty, price, net, status, ship))
                if status == "Shipped":
                    inv_date = date.fromisoformat(ship)
                    if inv_date > END:
                        continue
                    due = inv_date + timedelta(days=cust[4])
                    paid, paid_on = pay(rnd, inv_date, due, net)
                    invoices.append((f"MI{o:05d}", f"SO{o:05d}", cust[0], inv_date.isoformat(), due.isoformat(), net, paid, paid_on))
    write("manufacturing", "sales_orders", ["order_no", "order_date", "customer_id", "sku", "quantity", "unit_price", "net_amount", "status", "ship_date"], orders)
    write("manufacturing", "invoices", ["invoice_no", "order_no", "customer_id", "invoice_date", "due_date", "amount", "paid_amount", "paid_date"], invoices)
    inv = []
    for mth in months():
        for sku in products:
            inv.append((month_end(mth).isoformat(), sku[0], "Finished goods", int(rnd.uniform(200, 1500)), sku[3]))
        for i, mat in enumerate(["Steel coil", "Aluminium ingot", "Rubber compound", "Filter media", "Fasteners", "Packaging"]):
            inv.append((month_end(mth).isoformat(), f"RM{i + 1:02d}", "Raw material", int(rnd.uniform(2000, 9000) * (1.25 if mth.month in (2, 3) else 1)),
                        [85, 210, 160, 40, 6, 12][i]))
    write("manufacturing", "inventory", ["snapshot_date", "item_code", "item_type", "quantity_on_hand", "unit_cost"], inv)


# ---- insurance -----------------------------------------------------------------------------------------------------------
def insurance():
    rnd = random.Random(202)
    lines = {"Motor": (14000, 0.68, 0.45), "Health": (22000, 0.74, 0.35), "Property": (48000, 0.42, 0.08), "Travel": (1800, 0.38, 0.12)}
    channels = {"Agent": 0.42, "Broker": 0.22, "Bancassurance": 0.2, "Online": 0.16}
    agents = []
    for i in range(1, 41):
        ch = "Agent" if i <= 28 else "Broker"
        region = rnd.choice(list(CITIES))
        agents.append((f"AG{i:03d}", f"{rnd.choice(NAMES)} {rnd.choice(SURNAMES)}" if ch == "Agent" else f"{rnd.choice(['Secure', 'Shield', 'Trust', 'Prime'])} Insurance Brokers {i}",
                       ch, rnd.choice(CITIES[region]), region))
    write("insurance", "agents", ["agent_id", "agent_name", "channel", "branch", "region"], agents)
    policies, claims, p, k = [], [], 0, 0
    for mth in months():
        for line, (avg, loss, freq) in lines.items():
            for _ in range(int((260 if line == "Motor" else 170 if line == "Health" else 40 if line == "Property" else 120) * growth(mth, 0.15) * rnd.uniform(0.9, 1.1))):
                p += 1
                ch = rnd.choices(list(channels), weights=list(channels.values()))[0]
                ag = rnd.choice([a for a in agents if a[2] == ch]) if ch in ("Agent", "Broker") else None
                branch = ag[3] if ag else rnd.choice(CITIES[rnd.choice(list(CITIES))])
                start = mth + timedelta(days=rnd.randint(0, 27))
                if start > END:
                    continue
                prem = money(avg * rnd.lognormvariate(0, 0.35))
                term = 30 if line == "Travel" else 365
                end = start + timedelta(days=term - 1)
                status = "Cancelled" if rnd.random() < 0.03 else ("Expired" if end < AS_OF else "Active")
                renewal = "Yes" if rnd.random() < (0.55 if start >= date(2026, 4, 1) else 0.4) else "No"
                policies.append((f"P{p:06d}", line, ch, ag[0] if ag else "", branch, start.isoformat(), end.isoformat(), prem,
                                 money(prem * {"Motor": 25, "Health": 20, "Property": 300, "Travel": 120}[line]), status, renewal))
                if status != "Cancelled" and rnd.random() < freq:
                    loss_date = start + timedelta(days=rnd.randint(1, max(2, min(term - 1, (AS_OF - start).days))))
                    if loss_date > AS_OF:
                        continue
                    k += 1
                    reported = loss_date + timedelta(days=rnd.randint(0, 20))
                    if reported > AS_OF:
                        continue
                    amount = money(prem / freq * loss * rnd.lognormvariate(0, 0.6) * (1.25 if line == "Health" and loss_date >= date(2026, 5, 1) else 1))
                    age = (AS_OF - reported).days
                    st = "Rejected" if rnd.random() < 0.07 else ("Open" if rnd.random() < max(0.05, 1 - age / 120) else "Settled")
                    paid = money(amount * rnd.uniform(0.7, 1.0)) if st == "Settled" else 0.0
                    settled = (reported + timedelta(days=rnd.randint(7, 110))).isoformat() if st == "Settled" else ""
                    if settled and date.fromisoformat(settled) > AS_OF:
                        st, paid, settled = "Open", 0.0, ""
                    reserve = money(amount * 0.85) if st == "Open" else 0.0
                    claims.append((f"C{k:06d}", f"P{p:06d}", line, loss_date.isoformat(), reported.isoformat(), st, amount, paid, settled, reserve))
    write("insurance", "policies", ["policy_no", "product_line", "channel", "agent_id", "branch", "start_date", "end_date", "premium", "sum_insured",
                                    "status", "is_renewal"], policies)
    write("insurance", "claims", ["claim_no", "policy_no", "product_line", "loss_date", "reported_date", "status", "claimed_amount", "paid_amount",
                                  "settled_date", "reserve_amount"], claims)
    exp = []
    prem_by = {}
    for x in policies:
        if x[9] != "Cancelled":
            prem_by[(x[5][:7], x[1])] = prem_by.get((x[5][:7], x[1]), 0) + x[7]
    for (m, line), prem in sorted(prem_by.items()):
        exp.append((m + "-01", line, money(prem * rnd.uniform(0.09, 0.13)), money(prem * rnd.uniform(0.14, 0.19))))
    write("insurance", "expenses", ["month", "product_line", "commission", "operating_expense"], exp)


# ---- logistics -----------------------------------------------------------------------------------------------------------
def logistics():
    rnd = random.Random(303)
    lanes = [("Mumbai", "Delhi", 1420), ("Delhi", "Kolkata", 1530), ("Chennai", "Bengaluru", 350), ("Pune", "Hyderabad", 560),
             ("Ahmedabad", "Mumbai", 525), ("Delhi", "Jaipur", 280), ("Kolkata", "Guwahati", 1030), ("Bengaluru", "Kochi", 550),
             ("Hyderabad", "Chennai", 630), ("Mumbai", "Bengaluru", 985), ("Indore", "Delhi", 810), ("Lucknow", "Patna", 530)]
    vtypes = {"20 ft container": (9, 0.9), "32 ft multi-axle": (18, 1.0), "14 ft LCV": (4, 0.7), "Trailer 40 ft": (25, 1.25)}
    vehicles = []
    for i in range(1, 61):
        vt = rnd.choices(list(vtypes), weights=[3, 4, 3, 1])[0]
        vehicles.append((f"V{i:03d}", vt, vtypes[vt][0], "Own" if i <= 40 else "Hired", rnd.choice(["Mumbai", "Delhi", "Chennai", "Kolkata"])))
    write("logistics", "vehicles", ["vehicle_id", "vehicle_type", "capacity_tonnes", "ownership", "home_depot"], vehicles)
    inds = ["FMCG", "Pharma", "Auto", "Electronics", "Textiles", "Chemicals"]
    customers = []
    for i in range(1, 46):
        ind = rnd.choice(inds)
        customers.append((f"LC{i:03d}", f"{rnd.choice(['Apex', 'Sunrise', 'Vertex', 'Bharat', 'Ocean', 'Everest', 'Lotus', 'Indus'])} {ind} Ltd {i}",
                          ind, rnd.choice(list(CITIES)), rnd.choice([15, 30, 45])))
    load = {"20 ft container": (0.5, 1.0), "32 ft multi-axle": (0.45, 0.95), "14 ft LCV": (0.65, 1.0), "Trailer 40 ft": (0.3, 0.85)}
    write("logistics", "customers", ["customer_id", "customer_name", "industry", "region", "payment_terms_days"], customers)
    ships, invs, s = [], [], 0
    for d in days():
        for _ in range(int(rnd.uniform(18, 30) * growth(d, 0.1))):
            s += 1
            o, dest, km = rnd.choice(lanes)
            v = rnd.choice(vehicles)
            cust = rnd.choice(customers)
            cap = v[2]
            weight = round(min(cap, cap * rnd.uniform(*load[v[1]])), 1)
            transit = max(1, round(km / 450))
            promised = d + timedelta(days=transit + 1)
            late = rnd.random() < (0.12 + (0.14 if (o, dest) in (("Delhi", "Kolkata"), ("Kolkata", "Guwahati")) and d.month in (7, 8, 9) else 0))
            delivered = promised + timedelta(days=rnd.randint(1, 4)) if late else promised - timedelta(days=rnd.randint(0, 1))
            status = "Cancelled" if rnd.random() < 0.015 else ("In transit" if delivered > AS_OF else "Delivered")
            cost_km = (cap ** 0.5) * 4.6 + 2.1 * vtypes[v[1]][1] + 3.2              # what a km costs this vehicle
            revenue = money(km * cost_km * rnd.uniform(1.12, 1.42) * (0.92 if cust[2] == "FMCG" else 1.0) + 1500) if status != "Cancelled" else 0.0
            fuel = money(km * (cap ** 0.5) * 4.6 * rnd.uniform(0.95, 1.08) * (1.07 if d >= date(2026, 3, 1) else 1)) if status != "Cancelled" else 0.0
            toll = money(km * 2.1 * vtypes[v[1]][1]) if status != "Cancelled" else 0.0
            driver = money(km * 3.2) if status != "Cancelled" else 0.0
            ships.append((f"SH{s:06d}", d.isoformat(), cust[0], v[0], o, dest, f"{o}-{dest}", km, weight, promised.isoformat(),
                          delivered.isoformat() if status == "Delivered" else "", status, revenue, fuel, toll, driver))
            if status == "Delivered":
                due = delivered + timedelta(days=cust[4])
                paid, paid_on = pay(rnd, delivered, due, revenue, 0.3, 0.02)
                invs.append((f"LI{s:06d}", f"SH{s:06d}", cust[0], delivered.isoformat(), due.isoformat(), revenue, paid, paid_on))
    write("logistics", "shipments", ["shipment_id", "booking_date", "customer_id", "vehicle_id", "origin", "destination", "lane", "distance_km",
                                     "weight_tonnes", "promised_date", "delivered_date", "status", "freight_revenue", "fuel_cost", "toll_cost",
                                     "driver_cost"], ships)
    write("logistics", "invoices", ["invoice_no", "shipment_id", "customer_id", "invoice_date", "due_date", "amount", "paid_amount", "paid_date"], invs)


# ---- SaaS ----------------------------------------------------------------------------------------------------------------
def saas():
    rnd = random.Random(404)
    plans = {"Starter": 2500, "Growth": 9000, "Enterprise": 42000}
    sources = {"Organic search": 0.16, "Paid ads": 0.09, "Referral": 0.24, "Partner": 0.2, "Webinar": 0.12}
    customers, trials, mrr_rows, usage, invoices = [], [], [], [], []
    active = {}                                                        # customer_id -> [plan, mrr, seats, segment]
    c = t = 0
    for mth in months():
        for _ in range(int(rnd.uniform(90, 130) * growth(mth, 0.2))):
            t += 1
            src = rnd.choices(list(sources), weights=[30, 30, 15, 10, 15])[0]
            sd = mth + timedelta(days=rnd.randint(0, 27))
            if sd > END:
                continue
            conv = rnd.random() < sources[src] * (1.15 if mth >= date(2026, 6, 1) and src == "Webinar" else 1)
            cd = sd + timedelta(days=14)
            if conv and cd <= END:
                c += 1
                seg = rnd.choices(["SMB", "Mid-market", "Enterprise"], weights=[65, 28, 7])[0]
                plan = {"SMB": "Starter", "Mid-market": "Growth", "Enterprise": "Enterprise"}[seg] if rnd.random() < 0.8 else rnd.choice(list(plans))
                seats = {"Starter": rnd.randint(3, 10), "Growth": rnd.randint(10, 40), "Enterprise": rnd.randint(40, 300)}[plan]
                cid = f"SC{c:04d}"
                customers.append((cid, f"{rnd.choice(['Nimbus', 'Cobalt', 'Saffron', 'Quanta', 'Zenith', 'Pixel', 'Harbor', 'Monsoon'])} {rnd.choice(['Labs', 'Tech', 'Retail', 'Health', 'Finserv', 'Foods'])} {c}",
                                  seg, rnd.choice(list(CITIES)), cd.isoformat(), src))
                active[cid] = [plan, money(plans[plan] * (seats / {"Starter": 5, "Growth": 20, "Enterprise": 100}[plan]) ** 0.6), seats, seg]
                trials.append((f"T{t:05d}", sd.isoformat(), src, "Yes", cd.isoformat(), cid))
            else:
                trials.append((f"T{t:05d}", sd.isoformat(), src, "No", "", ""))
        snap = month_end(mth)
        for cid in list(active):
            plan, mrr, seats, seg = active[cid]
            churn = {"SMB": 0.035, "Mid-market": 0.018, "Enterprise": 0.006}[seg] * (1.4 if plan == "Starter" and mth >= date(2026, 5, 1) else 1)
            if rnd.random() < churn:
                del active[cid]
                continue
            if rnd.random() < 0.05:
                seats = int(seats * rnd.uniform(1.1, 1.5))
                mrr = money(mrr * seats / active[cid][2])
            elif rnd.random() < 0.02:
                seats = max(1, int(seats * rnd.uniform(0.6, 0.9)))
                mrr = money(mrr * seats / active[cid][2])
            active[cid] = [plan, mrr, seats, seg]
            mrr_rows.append((snap.isoformat(), cid, plan, mrr, seats))
            users = int(seats * rnd.uniform(0.45, 0.95))
            usage.append((mth.isoformat(), cid, users, int(users * rnd.uniform(12, 40))))
            due = mth + timedelta(days=15)
            paid, paid_on = pay(rnd, mth, due, mrr, 0.15, 0.012)
            invoices.append((f"SI{len(invoices) + 1:06d}", cid, mth.isoformat(), due.isoformat(), mrr, paid, paid_on))
    write("saas", "customers", ["customer_id", "company_name", "segment", "region", "customer_since", "acquisition_source"], customers)
    write("saas", "trials", ["trial_id", "signup_date", "source", "converted", "converted_date", "customer_id"], trials)
    write("saas", "mrr_snapshots", ["snapshot_date", "customer_id", "plan", "mrr", "seats"], mrr_rows)
    write("saas", "usage_monthly", ["month", "customer_id", "active_users", "sessions"], usage)
    write("saas", "invoices", ["invoice_no", "customer_id", "invoice_date", "due_date", "amount", "paid_amount", "paid_date"], invoices)


# ---- healthcare ----------------------------------------------------------------------------------------------------------
def healthcare():
    rnd = random.Random(505)
    depts = [("D01", "Cardiology", 40, 6.2, 145000), ("D02", "Orthopaedics", 35, 5.1, 120000), ("D03", "General Medicine", 60, 3.8, 42000),
             ("D04", "Obstetrics and Gynaecology", 30, 3.0, 55000), ("D05", "Paediatrics", 25, 2.9, 32000), ("D06", "Oncology", 20, 7.4, 210000),
             ("D07", "Neurology", 18, 6.0, 160000), ("D08", "General Surgery", 32, 4.2, 88000)]
    write("healthcare", "departments", ["department_id", "department_name", "beds"], [d[:3] for d in depts])
    payers = {"Cash": 0.3, "Insurance (TPA)": 0.45, "Government scheme": 0.15, "Corporate": 0.1}
    tpas = ["MediAssist TPA", "Paramount Health TPA", "HealthIndia TPA", "Vidal TPA", "Raksha TPA"]
    adm, claims, opd, a = [], [], [], 0
    for d in days():
        for dept in depts:
            did, _, beds, alos, bill = dept
            n = rnd.randint(0, max(1, int(beds / alos * 0.95 * (1.12 if d.month in (7, 8, 9) and did in ("D03", "D05") else 1) * 1.4)))
            for _ in range(n):
                a += 1
                los = max(1, int(rnd.gammavariate(2.0, alos / 2.0)))
                discharge = d + timedelta(days=los)
                payer = rnd.choices(list(payers), weights=list(payers.values()))[0]
                amount = money(bill * rnd.lognormvariate(0, 0.35) * (los / alos) ** 0.5)
                readm = "Yes" if rnd.random() < (0.11 if did in ("D01", "D06") else 0.06) else "No"
                status = "Admitted" if discharge > AS_OF else "Discharged"
                adm.append((f"A{a:06d}", d.isoformat(), discharge.isoformat() if status == "Discharged" else "", did, payer,
                            rnd.choice(tpas) if payer == "Insurance (TPA)" else "", amount, readm, status))
                if payer == "Insurance (TPA)" and status == "Discharged":
                    sub = discharge + timedelta(days=rnd.randint(1, 5))
                    if sub > AS_OF:
                        continue
                    age = (AS_OF - sub).days
                    st = "Denied" if rnd.random() < 0.06 else ("Pending" if rnd.random() < max(0.025, 1 - age / 75) else "Settled")
                    approved = money(amount * rnd.uniform(0.82, 0.98)) if st != "Denied" else 0.0
                    settled_on = sub + timedelta(days=rnd.randint(15, 70))
                    if st == "Settled" and settled_on > AS_OF:
                        st = "Pending"
                    claims.append((f"TC{len(claims) + 1:06d}", f"A{a:06d}", adm[-1][5], sub.isoformat(), money(amount), approved,
                                   approved if st == "Settled" else 0.0, st, settled_on.isoformat() if st == "Settled" else ""))
            visits = int(rnd.uniform(20, 70) * (0 if d.weekday() == 6 else 1) * growth(d, 0.08))
            opd.append((d.isoformat(), did, visits, money(visits * rnd.uniform(600, 1100))))
    write("healthcare", "admissions", ["admission_id", "admit_date", "discharge_date", "department_id", "payer_type", "payer_name", "bill_amount",
                                       "readmitted_within_30_days", "status"], adm)
    write("healthcare", "tpa_claims", ["claim_id", "admission_id", "payer_name", "submitted_date", "claim_amount", "approved_amount", "settled_amount",
                                       "status", "settled_date"], claims)
    write("healthcare", "opd_visits", ["visit_date", "department_id", "visits", "revenue"], opd)


if __name__ == "__main__":
    for f in (manufacturing, insurance, logistics, saas, healthcare):
        f()
        print("written", f.__name__)
