"""The industry samples (manufacturing, insurance, logistics, SaaS, healthcare): installed with their industry, training and
approved measures; every verified question runs; key figures match a separate calculation from the CSV files; each has sample
questions for the Ask page and a ready-made executive report arranged for its industry; installing again changes nothing."""
import csv
from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest

from tests.conftest import H
from tests.test_platform import ask

BASE = Path(__file__).resolve().parent.parent / "sample_data"
SAMPLES = {"manufacturing": "Sample: Manufacturing", "insurance": "Sample: Insurance", "logistics": "Sample: Logistics",
           "saas": "Sample: SaaS", "healthcare": "Sample: Healthcare"}


def _csv(folder, name):
    with open(BASE / folder / f"{name}.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _f(x):
    return float(x or 0)


def _conn(c, key):
    return next(x for x in c.get("/api/connections").json() if x["name"] == SAMPLES[key])


def _spec(key):
    import json
    return json.loads((BASE / f"{key}_training.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("key", list(SAMPLES))
def test_each_sample_is_installed_with_its_industry_training_and_measures(admin, key):
    c, _, _ = admin
    conn = _conn(c, key)
    spec = _spec(key)
    assert conn["industry"] == key and conn["currency"] == "INR" and conn["table_count"] == len(list((BASE / key).glob("*.csv")))
    ms = c.get(f"/api/measures/{conn['id']}").json()["measures"]
    assert {m["key"] for m in ms} == {m["key"] for m in spec["measures"]} and all(m["status"] == "approved" for m in ms)
    qs = c.get(f"/api/connections/{conn['id']}/sample-questions").json()["questions"]
    assert qs == spec["sample_questions"][:10] and len(qs) >= 9


@pytest.mark.parametrize("key", list(SAMPLES))
def test_every_verified_question_runs(admin, key):
    from app import engine
    from app.db import SessionLocal
    from app.deps import get_settings
    from app.models import Connection, User
    with SessionLocal() as db:
        conn = db.query(Connection).filter(Connection.name == SAMPLES[key]).first()
        user = db.query(User).filter(User.email == "admin@test.local").first()
        cfg = get_settings(db, user.company_id)
        for e in _spec(key)["examples"]:
            assert engine.run_sql(db, conn, e["sql"], cfg, user)["rows"], e["question"]


def _run(c, model, key, q):
    run = ask(c, _conn(c, key)["id"], model, q)["run"]
    assert run["status"] == "success", (q, run.get("error"))
    return {r[0] if not hasattr(r[0], "isoformat") else r[0]: r for r in run["rows"]}, run


def test_manufacturing_figures(admin):
    c, _, model = admin
    prod = _csv("manufacturing", "production")
    rows, _ = _run(c, model, "manufacturing", "What is monthly production output?")
    assert sum(r[1] for r in rows.values()) == sum(int(p["units_produced"]) for p in prod)
    fam = {p["sku"]: p["product_family"] for p in _csv("manufacturing", "products")}
    made, scrap = defaultdict(int), defaultdict(int)
    for p in prod:
        made[fam[p["sku"]]] += int(p["units_produced"])
        scrap[fam[p["sku"]]] += int(p["units_scrapped"])
    rows, _ = _run(c, model, "manufacturing", "What is the scrap rate by product family?")
    for f in made:
        assert rows[f][3] == pytest.approx(round(100 * scrap[f] / made[f], 2), abs=0.01)
    assert next(iter(rows)) == "Gaskets and seals"                              # the family with the built-in scrap problem
    rows, _ = _run(c, model, "manufacturing", "What is monthly net sales?")
    assert sum(r[1] for r in rows.values()) == pytest.approx(sum(_f(i["amount"]) for i in _csv("manufacturing", "invoices")), rel=1e-9)


def test_insurance_figures(admin):
    c, _, model = admin
    pol = [p for p in _csv("insurance", "policies") if p["status"] != "Cancelled"]
    cl = [x for x in _csv("insurance", "claims") if x["status"] != "Rejected"]
    rows, _ = _run(c, model, "insurance", "What is gross written premium by channel?")
    assert sum(r[1] for r in rows.values()) == pytest.approx(sum(_f(p["premium"]) for p in pol), rel=1e-9)
    rows, _ = _run(c, model, "insurance", "What is the loss ratio by product line?")
    gwp = sum(_f(p["premium"]) for p in pol if p["product_line"] == "Health")
    inc = sum(_f(x["paid_amount"]) + _f(x["reserve_amount"]) for x in cl if x["product_line"] == "Health")
    assert rows["Health"][3] == pytest.approx(round(100 * inc / gwp, 1), abs=0.05) and next(iter(rows)) == "Health"   # health runs worst
    rows, _ = _run(c, model, "insurance", "How old are the open claims?")
    assert sum(r[1] for r in rows.values()) == sum(1 for x in _csv("insurance", "claims") if x["status"] == "Open")


def test_logistics_figures(admin):
    c, _, model = admin
    ships = _csv("logistics", "shipments")
    rows, _ = _run(c, model, "logistics", "What is on-time delivery % by lane?")
    lane = [s for s in ships if s["status"] == "Delivered" and s["lane"] == "Kolkata-Guwahati"]
    on_time = sum(1 for s in lane if s["delivered_date"] <= s["promised_date"])
    assert rows["Kolkata-Guwahati"][2] == pytest.approx(round(100 * on_time / len(lane), 1), abs=0.05)
    assert list(rows)[:2] == ["Kolkata-Guwahati", "Delhi-Kolkata"]                 # the monsoon lanes are the latest
    rows, _ = _run(c, model, "logistics", "How many shipments and how much freight revenue each month?")
    assert sum(r[1] for r in rows.values()) == sum(1 for s in ships if s["status"] != "Cancelled")


def test_saas_figures(admin):
    c, _, model = admin
    snaps = _csv("saas", "mrr_snapshots")
    last = max(s["snapshot_date"] for s in snaps)
    rows, _ = _run(c, model, "saas", "What is MRR by plan in the latest month?")
    assert sum(r[1] for r in rows.values()) == pytest.approx(sum(_f(s["mrr"]) for s in snaps if s["snapshot_date"] == last), rel=1e-9)
    by = defaultdict(set)
    for s in snaps:
        by[s["snapshot_date"]].add(s["customer_id"])
    months = sorted(by)
    churned = {m: len(by[p] - by[m]) for p, m in zip(months, months[1:]) if by[p] - by[m]}
    rows, _ = _run(c, model, "saas", "How many customers churned each month?")
    assert {str(k)[:10]: r[1] for k, r in rows.items()} == churned


def test_healthcare_figures(admin):
    c, _, model = admin
    adm = _csv("healthcare", "admissions")
    rows, _ = _run(c, model, "healthcare", "How many admissions each month?")
    assert sum(r[1] for r in rows.values()) == len(adm)
    beds = {d["department_id"]: (d["department_name"], int(d["beds"])) for d in _csv("healthcare", "departments")}
    start, end = date(2026, 10, 1), date(2026, 11, 1)
    days = defaultdict(int)
    for a in adm:
        lo = max(date.fromisoformat(a["admit_date"]), start)
        hi = min(date.fromisoformat(a["discharge_date"]) if a["discharge_date"] else end, end)
        days[a["department_id"]] += max(0, (hi - lo).days)
    rows, _ = _run(c, model, "healthcare", "What was bed occupancy by department in October 2026?")
    for did, (name, n) in beds.items():
        assert rows[name][3] == pytest.approx(round(100 * days[did] / (n * 31), 1), abs=0.05)


@pytest.mark.parametrize("key,title,section", [("manufacturing", "Plant and business review", "Production and output"),
                                               ("insurance", "Underwriting review", "Loss, expense and combined ratios"),
                                               ("logistics", "Logistics operations review", "On-time delivery and service"),
                                               ("saas", "SaaS business review", "Customers, churn and retention"),
                                               ("healthcare", "Hospital performance review", "Capacity and occupancy")])
def test_each_sample_has_a_ready_made_report_arranged_for_its_industry(admin, key, title, section):
    c, _, _ = admin
    rep = next(r for r in c.get("/api/reports").json() if r["title"] == title)
    out = c.get(f"/api/bi/reports/{rep['id']}").json()
    assert out["status"] == "ok" and out["spec"]["layout"] == "executive" and out["spec"]["industry"] == key
    main = [s["title"] for s in out["spec"]["sections"] if s["role"] == "main"]
    assert main[0] == "Executive summary" and section in main
    assert len(out["results"]) == 6 and all(r["contract"]["data_source"]["illustrative"] for r in out["results"].values())
    found = next(cc for s in out["spec"]["sections"] for cc in s["components"] if cc["component_id"] == "computed_key_figures")["items"]
    assert 3 <= len(found) <= 5 and not any("Mrr totals" in it["text"] or "Active users totals" in it["text"] for it in found)
    assert c.get(f"/api/bi/reports/{rep['id']}/pdf").status_code == 200


def test_installing_again_changes_nothing(admin):
    from app import main
    from app.db import SessionLocal
    from app.models import BusinessMeasure, Connection, Report
    c, _, _ = admin
    company = c.get("/api/auth/me").json()["company"]["id"]
    with SessionLocal() as db:
        before = (db.query(Connection).count(), db.query(Report).count(), db.query(BusinessMeasure).count())
    main.add_samples(company)
    with SessionLocal() as db:
        assert (db.query(Connection).count(), db.query(Report).count(), db.query(BusinessMeasure).count()) == before


def test_a_shared_question_is_answered_for_the_sample_being_asked(admin):
    """The FMCG and manufacturing samples both have "What is monthly net sales?": each gets its own SQL."""
    c, _, model = admin
    _, fm = _run(c, model, "manufacturing", "What is monthly net sales?")
    assert "credit_note" not in fm["final_sql"] and "invoices" in fm["final_sql"]
    fmcg = next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")
    run = ask(c, fmcg["id"], model, "What is monthly net sales?")["run"]
    assert "credit_note_lines" in run["final_sql"]
