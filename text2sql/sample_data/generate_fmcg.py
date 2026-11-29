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

    cn, cnl, dn, receipts, wo = accounting_events(customers, invoices, lines, payments)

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
    write("receipts.csv", receipts)
    write("credit_notes.csv", cn)
    write("credit_note_lines.csv", cnl)
    write("debit_notes.csv", dn)
    write("write_offs.csv", wo)
    print(f"{len(customers)} customers, {len(products)} products, {len(invoices)} invoices ({sum(i['status'] == 'Cancelled' for i in invoices)} cancelled), "
          f"{len(lines)} lines, {len(receipts)} receipts ({sum(r['status'] == 'Bounced' for r in receipts)} bounced, "
          f"{sum(1 for r in receipts if r['_unallocated'])} unallocated), {len(payments)} payment allocations, {len(cn)} credit notes, "
          f"{len(dn)} debit notes, {len(wo)} write-offs")


def accounting_events(customers, invoices, lines, payments):
    """What a real distributor's books also hold, added on top of the invoices and payments with a random source of their own
    (so the invoices and lines stay as they were):
    - cancelled invoices (status Cancelled, never paid; their lines stay, as in an ERP);
    - credit notes for returns (part quantities, cost reversed) and price adjustments, before the invoice is paid, and the
      customer pays the invoice less the credit note;
    - debit notes (freight recovery, late-payment interest), usually paid with the invoice;
    - short payments written off later, and old disputed invoices written off as bad debt;
    - receipts: one receipt can pay several invoices (Modern Trade and Wholesale pay weekly); payments.csv holds how each
      receipt is allocated to invoices; some cheques bounce (most are replaced by a new receipt); some money arrives without
      being allocated to an invoice yet (on account)."""
    r2 = random.Random(77)
    inv = {i["invoice_no"]: i for i in invoices}
    cust = {c["customer_id"]: c for c in customers}
    by_inv = {}
    for p in payments:
        by_inv.setdefault(p["invoice_no"], []).append(p)
    lines_of = {}
    for ln in lines:
        lines_of.setdefault(ln["invoice_no"], []).append(ln)
    for i in invoices:
        i["status"] = "Issued"
    issued = [i for i in invoices if date.fromisoformat(i["invoice_date"]) <= AS_OF - timedelta(days=10)]

    # cancelled invoices: never paid
    for i in r2.sample(issued, round(len(issued) * 0.006)):
        i["status"] = "Cancelled"
        for p in by_inv.pop(i["invoice_no"], []):
            payments.remove(p)

    def paid_after(no, d):
        ps = sorted(by_inv.get(no, []), key=lambda p: p["payment_date"])
        return ps and ps[0]["payment_date"] > d.isoformat() and ps[-1]

    cn, cnl, dn, wo = [], [], [], []
    cn_no, dn_no, wo_no = 700000, 800000, 600000
    for i in [x for x in issued if x["status"] == "Issued"]:
        d0 = date.fromisoformat(i["invoice_date"])
        roll = r2.random()
        if roll < 0.04:                                                  # a credit note, before the invoice is paid
            d = d0 + timedelta(days=r2.randint(4, 20))
            last = paid_after(i["invoice_no"], d)
            if d > AS_OF or (by_inv.get(i["invoice_no"]) and not last):
                continue
            cn_no += 1
            no, reason = f"CN{cn_no}", "Return" if r2.random() < 0.6 else "Price adjustment"
            net = gst = 0.0
            for k, ln in enumerate(r2.sample(lines_of[i["invoice_no"]], min(2, len(lines_of[i["invoice_no"]]))), 1):
                if reason == "Return":
                    share = r2.choice([0.1, 0.2, 0.25, 0.4])
                    qty = max(1, round(ln["quantity"] * share))
                    share = qty / ln["quantity"]
                    row = {"quantity": qty, "net_amount": round(ln["net_amount"] * share, 2), "gst_amount": round(ln["gst_amount"] * share, 2),
                           "cogs_amount": round(ln["cogs_amount"] * share, 2)}
                else:
                    share = r2.choice([0.02, 0.03, 0.05])
                    row = {"quantity": 0, "net_amount": round(ln["net_amount"] * share, 2), "gst_amount": round(ln["gst_amount"] * share, 2), "cogs_amount": 0.0}
                cnl.append({"credit_note_no": no, "line_no": k, "sku": ln["sku"], **row})
                net += row["net_amount"]
                gst += row["gst_amount"]
            total = round(net + gst, 2)
            cn.append({"credit_note_no": no, "credit_note_date": d.isoformat(), "customer_id": i["customer_id"], "invoice_no": i["invoice_no"],
                       "reason": reason, "net_amount": round(net, 2), "gst_amount": round(gst, 2), "total_amount": total})
            if last:                                                     # the customer pays the invoice less the credit note
                last["amount"] = round(last["amount"] - total, 2)
        elif roll < 0.048:                                               # a debit note
            d = d0 + timedelta(days=r2.randint(10, 60))
            if d > AS_OF:
                continue
            dn_no += 1
            amount = round(r2.uniform(500, 15000), 2)
            dn.append({"debit_note_no": f"DN{dn_no}", "debit_note_date": d.isoformat(), "customer_id": i["customer_id"], "invoice_no": i["invoice_no"],
                       "reason": r2.choice(["Freight recovery", "Late payment interest"]), "amount": amount})
            last = paid_after(i["invoice_no"], d)
            if last and r2.random() < 0.7:
                last["amount"] = round(last["amount"] + amount, 2)
        elif roll < 0.078 and by_inv.get(i["invoice_no"]):              # a short payment, written off later
            last = sorted(by_inv[i["invoice_no"]], key=lambda p: p["payment_date"])[-1]
            short = round(r2.uniform(50, 1500), 2)
            if last["amount"] > short:
                last["amount"] = round(last["amount"] - short, 2)
                d = date.fromisoformat(last["payment_date"]) + timedelta(days=r2.randint(30, 90))
                if d <= AS_OF:
                    wo_no += 1
                    wo.append({"write_off_no": f"WO{wo_no}", "invoice_no": i["invoice_no"], "write_off_date": d.isoformat(), "amount": short,
                               "reason": "Short payment"})
        if not by_inv.get(i["invoice_no"]) and d0 + timedelta(days=365) <= AS_OF:   # disputed for a year: bad debt
            wo_no += 1
            wo.append({"write_off_no": f"WO{wo_no}", "invoice_no": i["invoice_no"], "write_off_date": (d0 + timedelta(days=365)).isoformat(),
                       "amount": i["invoice_total"], "reason": "Bad debt"})

    # receipts: weekly receipts for Modern Trade and Wholesale, one per payment otherwise; payments.csv = allocations
    groups = {}
    for p in payments:
        c = cust[inv[p["invoice_no"]]["customer_id"]]
        d = date.fromisoformat(p["payment_date"])
        key = (c["customer_id"], d.isocalendar()[:2]) if c["channel"] in ("Modern Trade", "Wholesale") else (c["customer_id"], p["payment_id"])
        groups.setdefault(key, []).append(p)
    receipts, rc_no = [], 400000
    for (cid, _), ps in sorted(groups.items(), key=lambda kv: min(p["payment_date"] for p in kv[1])):
        rc_no += 1
        d = max(p["payment_date"] for p in ps)
        method = ps[0]["method"]
        for p in ps:
            p["payment_date"], p["method"], p["receipt_id"] = d, method, f"RC{rc_no}"
        receipts.append({"receipt_id": f"RC{rc_no}", "customer_id": cid, "receipt_date": d, "amount": round(sum(p["amount"] for p in ps), 2),
                         "method": method, "status": "Cleared", "bounced_date": "", "_unallocated": False})
    # bounced cheques: the allocation stays in the books, but the money never arrived; most are replaced by a new receipt
    pay_no = max(int(p["payment_id"][3:]) for p in payments)
    for r in [x for x in receipts if x["method"] == "Cheque" and date.fromisoformat(x["receipt_date"]) <= AS_OF - timedelta(days=10)]:
        if r2.random() >= 0.04:
            continue
        r["status"], r["bounced_date"] = "Bounced", (date.fromisoformat(r["receipt_date"]) + timedelta(days=5)).isoformat()
        again = date.fromisoformat(r["bounced_date"]) + timedelta(days=r2.randint(10, 30))
        if r2.random() < 0.7 and again <= AS_OF:
            rc_no += 1
            for p in [x for x in payments if x["receipt_id"] == r["receipt_id"]]:
                pay_no += 1
                payments.append({"payment_id": f"PAY{pay_no}", "invoice_no": p["invoice_no"], "payment_date": again.isoformat(), "amount": p["amount"],
                                 "method": "NEFT", "receipt_id": f"RC{rc_no}"})
            receipts.append({"receipt_id": f"RC{rc_no}", "customer_id": r["customer_id"], "receipt_date": again.isoformat(), "amount": r["amount"],
                             "method": "NEFT", "status": "Cleared", "bounced_date": "", "_unallocated": False})
    # money received on account, not yet allocated to an invoice
    for _ in range(25):
        rc_no += 1
        c = r2.choice(customers)
        receipts.append({"receipt_id": f"RC{rc_no}", "customer_id": c["customer_id"],
                         "receipt_date": (date(2026, 7, 1) + timedelta(days=r2.randint(0, 120))).isoformat(),
                         "amount": float(r2.randint(5, 50) * 10000), "method": r2.choice(["NEFT", "RTGS", "UPI"]), "status": "Cleared",
                         "bounced_date": "", "_unallocated": True})
    receipts.sort(key=lambda r: (r["receipt_date"], r["receipt_id"]))
    payments.sort(key=lambda p: (p["payment_date"], p["payment_id"]))
    return cn, cnl, dn, receipts, wo


def write(name, rows):
    cols = [k for k in rows[0] if not k.startswith("_")]
    with open(OUT / name, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


if __name__ == "__main__":
    main()
