"""The FMCG sample's accounting edge cases (data version 2), each checked against a separate calculation from the CSV files.

The rules: a cancelled invoice is neither sales nor a receivable; a credit note reduces net sales on its own date and what the
customer owes; a bounced cheque's allocation does not reduce what is owed; one receipt may pay several invoices; money on
account lowers a customer's balance but not any invoice's ageing; write-offs reduce what is owed; debit notes add to it but are
not sales; collections are cleared receipts only. The data itself holds together: unique invoice numbers, every allocation
belongs to a receipt, an allocated receipt equals its allocations."""
from collections import defaultdict
from datetime import date

import json
import pytest

from tests.test_bi_pilot import AS_OF, SPEC, _csv, _f, _open_items, _sales
from tests.test_platform import ask


@pytest.fixture(scope="module")
def fm(admin):
    c, _, model = admin
    conn = next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")
    return lambda q: ask(c, conn["id"], model, q)["run"]


def test_the_data_holds_together():
    invoices, receipts, payments = _csv("invoices"), _csv("receipts"), _csv("payments")
    assert len({i["invoice_no"] for i in invoices}) == len(invoices)                       # invoice numbers are unique
    rid = {r["receipt_id"]: r for r in receipts}
    alloc = defaultdict(float)
    for p in payments:
        assert p["receipt_id"] in rid
        alloc[p["receipt_id"]] += _f(p["amount"])
    several = [r for r in receipts if sum(1 for p in payments if p["receipt_id"] == r["receipt_id"]) > 1]
    assert len(several) > 100                                                                # one receipt pays several invoices
    for r in receipts:
        if r["receipt_id"] in alloc:
            assert _f(r["amount"]) == pytest.approx(alloc[r["receipt_id"]], abs=0.05)
    cancelled = {i["invoice_no"] for i in invoices if i["status"] == "Cancelled"}
    assert cancelled and not any(p["invoice_no"] in cancelled for p in payments)
    assert {r["status"] for r in receipts} == {"Cleared", "Bounced"} and sum(r["receipt_id"] not in alloc for r in receipts) == 25
    assert {n["reason"] for n in _csv("credit_notes")} == {"Return", "Price adjustment"}
    assert {w["reason"] for w in _csv("write_offs")} == {"Short payment", "Bad debt"}
    assert not [x for x in _open_items() if x[2] < -0.5]                                   # nobody owes a negative amount


def test_each_edge_case_is_counted_the_right_way(fm):
    items = {x[3]: x[2] for x in _open_items()}
    inv = {i["invoice_no"]: i for i in _csv("invoices")}
    ageing = fm("What is outstanding receivables by ageing bucket?")
    assert sum(r[1] for r in ageing["rows"]) == pytest.approx(sum(items.values()), abs=1)
    cancelled = next(i for i in inv.values() if i["status"] == "Cancelled")
    assert cancelled["invoice_no"] not in items                                             # not a receivable
    receipts = {r["receipt_id"]: r for r in _csv("receipts")}
    replaced = {p["invoice_no"] for p in _csv("payments") if receipts[p["receipt_id"]]["status"] == "Cleared"}
    unreplaced = [p for p in _csv("payments") if receipts[p["receipt_id"]]["status"] == "Bounced" and p["invoice_no"] not in replaced]
    assert unreplaced and all(p["invoice_no"] in items for p in unreplaced)                 # a bounced cheque left the invoice owed
    bad = [w for w in _csv("write_offs") if w["reason"] == "Bad debt"]
    assert bad and all(w["invoice_no"] not in items for w in bad)                           # written off: nothing owed
    sales = _sales()
    monthly = fm("What is monthly net sales?")
    assert sum(r[1] for r in monthly["rows"]) == pytest.approx(sum(x[3] for x in sales), rel=1e-9)
    assert sum(x[3] for x in sales) < sum(_f(i["net_amount"]) for i in inv.values())         # credit notes and cancellations reduce sales
    debit = sum(_f(d["amount"]) for d in _csv("debit_notes"))
    assert debit > 0 and sum(x[3] for x in sales) == pytest.approx(
        sum(_f(i["net_amount"]) for i in inv.values() if i["status"] == "Issued") - sum(_f(n["net_amount"]) for n in _csv("credit_notes")), rel=1e-9)


def test_money_on_account_and_credit_limits(fm):
    receipts, payments = _csv("receipts"), _csv("payments")
    allocated = {p["receipt_id"] for p in payments}
    on_account = defaultdict(float)
    for r in receipts:
        if r["status"] == "Cleared" and r["receipt_id"] not in allocated:
            on_account[r["customer_id"]] += _f(r["amount"])
    names = {c["customer_id"]: c for c in _csv("customers")}
    got = {r[0]: r[2] for r in fm("How much money have we received that is not yet allocated to an invoice?")["rows"]}
    assert got == pytest.approx({names[k]["customer_name"]: v for k, v in on_account.items()}, abs=0.01)
    owed = defaultdict(float)
    for cid, _, left, _ in _open_items():
        owed[cid] += left
    over = {names[k]["customer_name"]: owed[k] - on_account.get(k, 0) for k in owed
            if owed[k] - on_account.get(k, 0) > _f(names[k]["credit_limit"])}
    got = {r[0]: r[3] for r in fm("Which customers are over their credit limit?")["rows"]}
    assert got == pytest.approx(over, abs=0.05)


def test_collections_credit_notes_write_offs_and_cancellations(fm):
    cleared = defaultdict(float)
    for r in _csv("receipts"):
        if r["status"] == "Cleared":
            cleared[r["receipt_date"][:7]] += _f(r["amount"])
    got = {str(r[0])[:7]: r[1] for r in fm("How much was collected each month?")["rows"]}
    assert got == pytest.approx(dict(cleared), abs=0.05)
    bounced = fm("Which cheques bounced and for how much?")
    assert bounced["row_count"] == sum(r["status"] == "Bounced" for r in _csv("receipts"))
    cn = defaultdict(float)
    for n in _csv("credit_notes"):
        if n["credit_note_date"] >= "2026-04-01":
            cn[n["reason"]] += _f(n["net_amount"])
    assert {r[0]: r[2] for r in fm("What were the credit notes by reason this financial year?")["rows"]} == pytest.approx(dict(cn), abs=0.05)
    wo = defaultdict(float)
    for w in _csv("write_offs"):
        wo[w["reason"]] += _f(w["amount"])
    assert {r[0]: r[2] for r in fm("How much was written off, by reason?")["rows"]} == pytest.approx(dict(wo), abs=0.05)
    rows = fm("How many invoices were cancelled, and for how much?")["rows"]
    assert rows[0][0] == sum(i["status"] == "Cancelled" for i in _csv("invoices"))


def test_the_training_describes_every_new_table():
    text = SPEC["dictionary"][0]["content"]
    for t in ("credit_notes", "credit_note_lines", "debit_notes", "receipts", "payments", "write_offs", "status"):
        assert t in text
    assert {d["title"] for d in SPEC["documentation"]} >= {"Credit notes", "Bounced cheques", "Write-offs and cancelled invoices",
                                                           "Receipts, allocations and money on account"}
    assert date(2026, 10, 31) == AS_OF


def test_an_installed_first_version_sample_is_upgraded_once_keeping_steward_changes(admin):
    """An installation from before data version 2: its sample folder holds the first five files and its training the old SQL. On
    the next start the files are added and the tables re-read; unchanged examples, notes and measures move to version 2; anything
    a steward changed stays; it happens once."""
    from app import config, main
    from app.db import SessionLocal
    from app.models import BusinessMeasure, Connection, Setting, TrainingItem
    from tests.conftest import H
    c, _, _ = admin
    made = c.post("/api/admin/companies", headers=H, json={"name": "Theta Upgrade Ltd", "admin_email": "boss@theta.test", "admin_name": "Th Theta", "samples": True}).json()
    company = made["id"] if "id" in made else made["company"]["id"]
    with SessionLocal() as db:                                     # make it look like a first-version install
        conn = db.query(Connection).filter(Connection.company_id == company, Connection.name == "Sample: FMCG distribution").one()
        folder = config.FILES_DIR / str(conn.id)
        for f in folder.iterdir():
            if f.name not in main.V1_FILES["fmcg_training.json"]:
                f.unlink()
        for e in SPEC["examples"]:
            t = db.query(TrainingItem).filter(TrainingItem.connection_id == conn.id, TrainingItem.question == e["question"]).one()
            if e.get("added_later"):
                db.delete(t)
            elif e.get("replaces"):
                t.sql = e["replaces"] + ("  -- a steward's change" if e["question"] == "What is net sales by region?" else "")
        m = db.query(BusinessMeasure).filter(BusinessMeasure.connection_id == conn.id, BusinessMeasure.key == "net_sales").one()
        old = next(x for x in SPEC["measures"] if x["key"] == "net_sales")["replaces"]
        for k, v in old.items():
            setattr(m, k, v)
        m.approved = {**(m.approved or {}), **old}
        db.delete(db.get(Setting, main._sample_flag("data_v2:fmcg_training.json", company)))
        db.commit()
        conn_id = conn.id
    main.upgrade_sample_data("fmcg_training.json", company)
    main.upgrade_sample_data("fmcg_training.json", company)        # a second start changes nothing
    with SessionLocal() as db:
        conn = db.get(Connection, conn_id)
        assert {f.name for f in (config.FILES_DIR / str(conn_id)).iterdir()} >= {"receipts.csv", "credit_notes.csv", "write_offs.csv"}
        assert "receipts" in str(conn.schema_json)
        pairs = {t.question: t.sql for t in db.query(TrainingItem).filter(TrainingItem.connection_id == conn_id, TrainingItem.kind == "sql_pair")}
        predictive = {e["question"] for e in json.loads((config.BASE_DIR / "sample_data" / "predictive_examples.json").read_text(encoding="utf-8"))["samples"]["Sample: FMCG distribution"]}
        assert len(set(pairs) - predictive) == 20 and "credit_note_lines" in pairs["What is monthly net sales?"]
        assert pairs["What is net sales by region?"].endswith("-- a steward's change")      # kept as the steward left it
        m = db.query(BusinessMeasure).filter(BusinessMeasure.connection_id == conn_id, BusinessMeasure.key == "net_sales").one()
        assert m.status == "approved" and m.version == 2 and "credit notes" in m.approved["formula"]
