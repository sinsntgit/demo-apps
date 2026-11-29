"""Generate the FMCG distribution sample (illustrative, invented data) - deterministic.

A fictional distributor in India selling packaged consumer goods to retailers, wholesalers and online sellers.
Amounts are in Indian rupees (INR). Data runs from 1 April 2025 to 31 October 2026; the as-of date for
receivables is 31 October 2026. Every name is invented; any resemblance to a real business is coincidental.

    python sample_data/generate_fmcg.py
"""
import csv
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).parent / "fmcg"
START, END = date(2025, 4, 1), date(2026, 10, 31)
AS_OF = END
rnd = random.Random(20261031)

CATEGORIES = {   # category: (GST rate %, base gross margin, seasonality by month 1..12)
    "Beverages": (12, 0.30, {3: 1.25, 4: 1.45, 5: 1.5, 6: 1.3, 11: 0.85, 12: 0.8, 1: 0.8}),
    "Snacks": (12, 0.34, {10: 1.25, 11: 1.3, 8: 1.1}),
    "Personal Care": (18, 0.42, {}),
    "Home Care": (18, 0.36, {10: 1.15}),
    "Dairy": (5, 0.18, {4: 1.1, 5: 1.1}),
    "Staples": (5, 0.14, {10: 1.2, 11: 1.15}),
}
PRODUCTS = [
    ("Beverages", "Sunvale", ["Mango Drink 200 ml", "Mango Drink 600 ml", "Lemon Fizz 500 ml", "Orange Fizz 1.25 l", "Packaged Water 1 l", "Cold Coffee 180 ml"]),
    ("Snacks", "Crunchmate", ["Salted Chips 52 g", "Masala Chips 90 g", "Bhujia 200 g", "Cream Biscuits 120 g", "Digestive Biscuits 250 g", "Peanut Mix 150 g"]),
    ("Personal Care", "Glowwell", ["Neem Soap 4x100 g", "Herbal Shampoo 340 ml", "Toothpaste 150 g", "Coconut Hair Oil 300 ml", "Talc 200 g", "Hand Wash 200 ml"]),
    ("Home Care", "Sparkleen", ["Detergent Powder 1 kg", "Detergent Liquid 1 l", "Dishwash Bar 3x150 g", "Floor Cleaner 975 ml", "Toilet Cleaner 500 ml", "Glass Cleaner 500 ml"]),
    ("Dairy", "Dairyday", ["Ghee 1 l", "Milk Powder 500 g", "Paneer 200 g", "Butter 100 g", "Curd 400 g"]),
    ("Staples", "Annapoorna Fields", ["Basmati Rice 5 kg", "Atta 10 kg", "Toor Dal 1 kg", "Sunflower Oil 1 l", "Iodised Salt 1 kg", "Sugar 1 kg"]),
]
# Products whose input costs rose from early 2026 (their gross margin declines)
COST_PRESSURE = {"Sunflower Oil 1 l": 0.10, "Ghee 1 l": 0.08, "Cold Coffee 180 ml": 0.07, "Masala Chips 90 g": 0.06, "Toor Dal 1 kg": 0.05}

REGIONS = {"North": ["Delhi", "Lucknow", "Jaipur", "Chandigarh"], "South": ["Bengaluru", "Chennai", "Hyderabad", "Kochi"],
           "East": ["Kolkata", "Bhubaneswar", "Patna", "Guwahati"], "West": ["Mumbai", "Pune", "Ahmedabad", "Indore"]}
CHANNELS = {   # channel: (customers, invoices per month, lines per invoice, case multiplier, terms in days, credit limit)
    "Modern Trade": (10, 6, (8, 14), 3.0, 45, 6_000_000),
    "General Trade": (36, 4, (4, 9), 1.0, 21, 1_200_000),
    "Wholesale": (14, 3, (5, 10), 2.6, 30, 3_500_000),
    "E-commerce": (6, 5, (6, 12), 1.6, 30, 2_500_000),
}
FIRST = ["Shree", "Jai", "Om", "Lakshmi", "Sai", "Ganesh", "Balaji", "Krishna", "Durga", "Annapurna", "Navkar", "Mahalaxmi",
         "Sri Venkatesa", "Vinayak", "Raj", "Bharat", "Ambika", "Kaveri", "Ganga", "Narmada", "Royal", "City", "Metro", "Green Leaf"]
SECOND = {"Modern Trade": ["SuperMart", "Fresh Mart", "Hypermarket", "Daily Needs Stores", "Value Mart"],
          "General Trade": ["Kirana Store", "Provision Store", "General Stores", "Traders", "Departmental Store"],
          "Wholesale": ["Wholesale Traders", "Distributors", "Agencies", "Trading Co."],
          "E-commerce": ["Quick Basket Online", "eGrocer", "DoorCart", "BuyFresh Online"]}


def months():
    d = START
    while d <= END:
        yield d
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def main():
    OUT.mkdir(exist_ok=True)
    products = []
    sku = 1000
    for cat, brand, names in PRODUCTS:
        for name in names:
            sku += 1
            mrp = round(rnd.uniform(20, 120) if cat in ("Beverages", "Snacks") else rnd.uniform(45, 650), 0)
            price = round(mrp * rnd.uniform(0.70, 0.80), 2)           # distributor's selling price to the trade, before GST
            products.append({"sku": f"SKU{sku}", "product_name": f"{brand} {name}", "category": cat, "brand": brand,
                             "mrp": mrp, "selling_price": price, "gst_rate": CATEGORIES[cat][0], "case_size": rnd.choice([12, 24, 24, 36, 48]),
                             "_base_margin": CATEGORIES[cat][1] + rnd.uniform(-0.04, 0.04), "_short": name})

    customers, cid = [], 2000
    used = set()
    for channel, (n, *_rest) in CHANNELS.items():
        terms, limit = CHANNELS[channel][4], CHANNELS[channel][5]
        for _ in range(n):
            cid += 1
            region = rnd.choice(list(REGIONS))
            city = rnd.choice(REGIONS[region])
            while True:
                name = f"{rnd.choice(FIRST)} {rnd.choice(SECOND[channel])}"
                if name not in used:
                    used.add(name)
                    break
            customers.append({"customer_id": f"C{cid}", "customer_name": f"{name}, {city}", "channel": channel, "region": region, "city": city,
                              "payment_terms_days": terms, "credit_limit": limit,
                              "_size": min(2.2, rnd.lognormvariate(0, 0.35)), "_payer": "slow" if rnd.random() < 0.12 else "late" if rnd.random() < 0.25 else "good",
                              "_since": START if rnd.random() < 0.85 else START + timedelta(days=rnd.randint(60, 400))})

    invoices, lines, payments = [], [], []
    inv_no, pay_no = 500000, 900000
    for m in months():
        idx = (m.year - START.year) * 12 + m.month - START.month
        growth = 1 + 0.012 * idx
        days_in = ((date(m.year + (m.month == 12), m.month % 12 + 1, 1)) - m).days
        for c in customers:
            if c["_since"] > m + timedelta(days=days_in - 1):
                continue
            ch = CHANNELS[c["channel"]]
            for _ in range(max(1, round(rnd.gauss(ch[1], 1)))):
                d = m + timedelta(days=rnd.randint(0, days_in - 1))
                if d < c["_since"] or d > END:
                    continue
                inv_no += 1
                inv = f"INV{inv_no}"
                net_total = gst_total = 0.0
                for ln, p in enumerate(rnd.sample(products, rnd.randint(*ch[2])), 1):
                    season = CATEGORIES[p["category"]][2].get(d.month, 1.0)
                    volume = {"Beverages": 2.5, "Snacks": 4.0}.get(p["category"], 1.0)          # low-priced packs sell in larger numbers
                    cases = max(1, round(rnd.lognormvariate(0.6, 0.6) * ch[3] * c["_size"] * season * growth * volume))
                    qty = cases * p["case_size"]
                    price = round(p["selling_price"] * (1 + 0.03 * (d >= date(2026, 4, 1))), 2)      # price list raised in April 2026
                    gross = round(qty * price, 2)
                    disc_pct = {"Modern Trade": 0.08, "Wholesale": 0.06, "E-commerce": 0.05}.get(c["channel"], 0.02) + rnd.choice([0, 0, 0.01, 0.02])
                    discount = round(gross * disc_pct, 2)
                    net = round(gross - discount, 2)
                    pressure = COST_PRESSURE.get(p["_short"], 0) * max(0, (d - date(2026, 1, 1)).days) / 300
                    unit_cost = p["selling_price"] * (1 - p["_base_margin"]) * (1 + pressure) * rnd.uniform(0.985, 1.015)
                    cogs = round(qty * unit_cost, 2)
                    gst = round(net * p["gst_rate"] / 100, 2)
                    lines.append({"invoice_no": inv, "line_no": ln, "sku": p["sku"], "quantity": qty, "unit_price": price, "gross_amount": gross,
                                  "discount_amount": discount, "net_amount": net, "gst_amount": gst, "cogs_amount": cogs})
                    net_total += net
                    gst_total += gst
                due = d + timedelta(days=c["payment_terms_days"])
                total = round(net_total + gst_total, 2)
                invoices.append({"invoice_no": inv, "invoice_date": d.isoformat(), "customer_id": c["customer_id"], "due_date": due.isoformat(),
                                 "net_amount": round(net_total, 2), "gst_amount": round(gst_total, 2), "invoice_total": total})
                # payments: good payers near the due date, late payers 2-6 weeks after, slow payers often months later or in part
                lag = {"good": rnd.randint(-8, 6), "late": rnd.randint(10, 45), "slow": rnd.randint(35, 150)}[c["_payer"]]
                paid_on = due + timedelta(days=lag)
                share = 1.0 if c["_payer"] != "slow" or rnd.random() < 0.6 else rnd.choice([0.4, 0.5, 0.7])
                if rnd.random() < 0.004:
                    share = 0.0                                                  # disputed, unpaid
                parts = [(paid_on, round(total * share, 2))]
                if 0 < share < 1:                                                # the rest follows one to four months later
                    parts.append((paid_on + timedelta(days=rnd.randint(30, 120)), round(total - parts[0][1], 2)))
                for on, amount in parts:
                    if amount and on <= AS_OF:
                        pay_no += 1
                        payments.append({"payment_id": f"PAY{pay_no}", "invoice_no": inv, "payment_date": on.isoformat(),
                                         "amount": amount, "method": rnd.choice(["NEFT", "NEFT", "RTGS", "Cheque", "UPI"])})

    # credit limits fit each customer's business: its recent monthly invoicing over its payment terms plus six weeks, rounded to 5 lakh
    billed = {}
    for inv in invoices:
        if inv["invoice_date"] >= "2026-08-01":
            billed[inv["customer_id"]] = billed.get(inv["customer_id"], 0) + inv["invoice_total"]
    for c in customers:
        monthly = billed.get(c["customer_id"], 0) / 3
        c["credit_limit"] = max(500_000, round(monthly * (c["payment_terms_days"] + 45) / 30.4 / 500_000 + 0.5) * 500_000)
    write("customers.csv", customers)
    write("products.csv", products)
    write("invoices.csv", invoices)
    write("invoice_lines.csv", lines)
    write("payments.csv", payments)
    print(f"{len(customers)} customers, {len(products)} products, {len(invoices)} invoices, {len(lines)} lines, {len(payments)} payments")


def write(name, rows):
    cols = [k for k in rows[0] if not k.startswith("_")]
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
