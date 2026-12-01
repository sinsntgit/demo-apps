"""AI Powered BI Assistant, step 5: the FMCG distribution pilot and hardening.

The rules: the bundled FMCG sample (invented, illustrative data in rupees) answers the pilot's six questions correctly -
checked against a separate calculation straight from the CSV files; the "Sales, Profitability and Receivables Review" is
generated from them, every figure computed on the server, amounts shown the Indian way, and every view of it (screen, PDF,
Excel) says the figures are illustrative. Hardening: the step-4 endpoints keep companies apart, results-only people get no
SQL in any export, and opening, refreshing and exporting the pilot report stays quick."""
import csv
import io
import json
import time
from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest

from tests.conftest import H
from tests.test_platform import ask
from tests.test_reports import _login

ROOT = Path(__file__).resolve().parents[1]
SPEC = json.loads((ROOT / "sample_data" / "fmcg_training.json").read_text(encoding="utf-8"))
AS_OF = date(2026, 10, 31)
REVIEW = "Sales, Profitability and Receivables Review"


def _csv(name):
    with open(ROOT / "sample_data" / "fmcg" / f"{name}.csv", encoding="utf-8") as f:
        return list(csv.DictReader(f))


@pytest.fixture(scope="module")
def fmcg(admin):
    client, _, model = admin
    conn = next(c for c in client.get("/api/connections").json() if c["name"] == "Sample: FMCG distribution")
    runs = {q: ask(client, conn["id"], model, q)["run"] for q in SPEC["pilot_questions"]}
    return {"c": client, "conn": conn, "model": model, "runs": runs}


def _f(x):
    return float(x) if x not in ("", None) else 0.0


def _sales():
    """Sales movements, worked out separately from the SQL: issued invoice lines, less credit-note lines on their own date."""
    inv = {i["invoice_no"]: i for i in _csv("invoices")}
    cn = {n["credit_note_no"]: n for n in _csv("credit_notes")}
    out = [(inv[ln["invoice_no"]]["invoice_date"], inv[ln["invoice_no"]]["customer_id"], ln["sku"], _f(ln["net_amount"]), _f(ln["cogs_amount"]))
           for ln in _csv("invoice_lines") if inv[ln["invoice_no"]]["status"] == "Issued"]
    out += [(cn[c["credit_note_no"]]["credit_note_date"], cn[c["credit_note_no"]]["customer_id"], c["sku"], -_f(c["net_amount"]), -_f(c["cogs_amount"]))
            for c in _csv("credit_note_lines")]
    return out


def _open_items():
    """(customer, days overdue, outstanding) per issued invoice: total + debit notes - credit notes - payments from receipts that
    did not bounce - write-offs, all up to the as-of date."""
    upto = lambda d: d and date.fromisoformat(d) <= AS_OF        # noqa: E731
    bounced = {r["receipt_id"] for r in _csv("receipts") if r["status"] == "Bounced" and upto(r["bounced_date"])}
    less = defaultdict(float)
    for p in _csv("payments"):
        if upto(p["payment_date"]) and p["receipt_id"] not in bounced:
            less[p["invoice_no"]] += _f(p["amount"])
    for n in _csv("credit_notes"):
        if upto(n["credit_note_date"]):
            less[n["invoice_no"]] += _f(n["total_amount"])
    for w in _csv("write_offs"):
        if upto(w["write_off_date"]):
            less[w["invoice_no"]] += _f(w["amount"])
    for d in _csv("debit_notes"):
        if upto(d["debit_note_date"]):
            less[d["invoice_no"]] -= _f(d["amount"])
    out = []
    for i in _csv("invoices"):
        if i["status"] != "Issued":
            continue
        left = _f(i["invoice_total"]) - less[i["invoice_no"]]
        if left > 0.5:
            out.append((i["customer_id"], (AS_OF - date.fromisoformat(i["due_date"])).days, left, i["invoice_no"]))
    return out


def test_the_sample_is_installed_in_rupees_with_its_training(fmcg):
    c, conn = fmcg["c"], fmcg["conn"]
    assert conn["currency"] == "INR" and "illustrative" in conn["description"].lower()
    items = c.get(f"/api/training/{conn['id']}").json()["items"]
    kinds = defaultdict(int)
    for it in items:
        kinds[it["kind"]] += 1
    predictive = json.loads((Path(__file__).parent.parent / "sample_data" / "predictive_examples.json").read_text(encoding="utf-8"))
    extra = len(predictive["samples"].get(SPEC["name"], []))                       # checked by tests/test_predictive_examples.py
    assert kinds["sql_pair"] - extra == len(SPEC["examples"]) == 20 and kinds["documentation"] == len(SPEC["documentation"]) and kinds["ddl"] == 1


def test_every_verified_example_runs(fmcg):
    c, conn, model = fmcg["c"], fmcg["conn"], fmcg["model"]
    for e in SPEC["examples"]:
        run = fmcg["runs"].get(e["question"]) or ask(c, conn["id"], model, e["question"])["run"]
        assert run["status"] == "success" and run["row_count"] > 0, e["question"]


def test_the_six_answers_match_a_separate_calculation(fmcg):
    runs = fmcg["runs"]
    q = SPEC["pilot_questions"]
    sales = _sales()
    monthly = runs[q[0]]
    assert monthly["row_count"] == 19 and sum(r[1] for r in monthly["rows"]) == pytest.approx(sum(x[3] for x in sales), rel=1e-9)
    cats = {r[0]: r[1] for r in runs[q[1]]["rows"]}
    sku_cat = {p["sku"]: p["category"] for p in _csv("products")}
    by_cat = defaultdict(float)
    for _, _, sku, net, _ in sales:
        by_cat[sku_cat[sku]] += net
    assert cats == pytest.approx(dict(by_cat), rel=1e-9)
    issued = sum(_f(i["net_amount"]) for i in _csv("invoices") if i["status"] == "Issued")
    assert sum(cats.values()) == pytest.approx(issued - sum(_f(n["net_amount"]) for n in _csv("credit_notes")), rel=1e-6)   # lines agree with headers
    top = runs[q[2]]["rows"][0]
    cust = {x["customer_id"]: x["customer_name"] for x in _csv("customers")}
    gp = defaultdict(float)
    for _, cid, _, net, cogs in sales:
        gp[cust[cid]] += net - cogs
    best = max(gp, key=gp.get)
    assert top[0] == best and top[4] == pytest.approx(gp[best], abs=0.01)
    declining = [r[0] for r in runs[q[3]]["rows"]]
    assert declining and all(r[4] <= -0.5 for r in runs[q[3]]["rows"])
    assert any("Sunflower Oil" in p for p in declining) and any("Ghee" in p for p in declining)      # the cost rises built into the data
    items = _open_items()
    ageing = runs[q[4]]["rows"]
    assert [r[0] for r in ageing] == ["Not yet due", "1-30 days", "31-60 days", "61-90 days", "Over 90 days"]   # natural order
    assert sum(r[1] for r in ageing) == pytest.approx(sum(x[2] for x in items), abs=1)
    over60 = defaultdict(float)
    for cid, days, left, _ in items:
        if days > 60:
            over60[cust[cid]] += left
    got = {r[0]: r[4] for r in runs[q[5]]["rows"]}
    assert got == pytest.approx(dict(over60), abs=0.05)


@pytest.fixture(scope="module")
def review(fmcg):
    c = fmcg["c"]
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{r['id']}" for r in fmcg["runs"].values()],
                                                       "template": "sales_profit_receivables", "audience": "CFO"}).json()
    assert gen["valid"], gen["errors"]
    rid = c.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    return {**fmcg, "gen": gen, "id": rid}


def test_the_pilot_review_is_generated_in_rupees_and_labelled_illustrative(review):
    gen = review["gen"]
    assert gen["spec"]["title"] == REVIEW                                       # the template names the report
    kinds = {c["type"] for s in gen["spec"]["sections"] for c in s["components"]}
    assert {"kpi", "line_chart", "bar_chart", "table", "executive_summary"} <= kinds
    assert all(r["contract"]["reporting_context"]["currency"] == "INR" and r["contract"]["data_source"]["illustrative"] for r in gen["results"].values())
    key = " ".join(it["text"] for s in gen["spec"]["sections"] for c in s["components"] if c["component_id"] == "computed_key_figures" for it in c["items"])
    assert " Cr" in key and "M " not in key                                     # lakh/crore, not millions
    sent = json.dumps(gen["generation"]["ai_saw"])
    assert "Sunflower" not in sent and "City Fresh Mart" not in sent            # names only: no rows went to the AI


def _pdf_text(content):
    import pypdfium2
    doc = pypdfium2.PdfDocument(content)
    return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))


def test_pdf_and_excel_say_illustrative_and_use_indian_amounts(review):
    c, rid = review["c"], review["id"]
    text = _pdf_text(c.get(f"/api/bi/reports/{rid}/pdf").content)
    assert REVIEW in text and "Illustrative figures" in text and "Illustrative data" in text
    monthly = review["runs"][SPEC["pilot_questions"][0]]["rows"]
    from app.bi_pdf import inr
    assert inr(monthly[0][1], compact=False) in text                           # e.g. ₹4,33,37,178.56 in the table
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(c.get(f"/api/bi/reports/{rid}/export.xlsx").content))
    about = [[x.value for x in row] for row in wb["About"].iter_rows()]
    assert any(r[0] == "Note" and "Illustrative" in str(r[1]) for r in about)
    assert len(wb.sheetnames) == 7


def test_indian_number_style():
    from app.bi_pdf import fmt_value, indian
    assert indian(12345678.9) == "1,23,45,678.90" and indian(999) == "999.00" and indian(-100000, 0) == "-1,00,000"
    meta = {"semantic_type": "currency"}
    assert fmt_value(43337178.56, meta, {}, "INR") == "₹4.33 Cr" and fmt_value(150000, meta, {}, "INR") == "₹1.5 L"
    assert fmt_value(150000, meta, {}, "INR", full=True) == "₹1,50,000.00" and fmt_value(150000, meta, {}, "GBP") == "£150.0K"


def test_hardening_other_companies_get_nothing_from_the_step_4_endpoints(review):
    c, rid = review["c"], review["id"]
    from tests.test_tenancy import _sign_in
    made = c.post("/api/admin/companies", headers=H, json={"name": "Delta Pilot Ltd", "admin_email": "boss@delta.test", "admin_name": "Di Delta", "samples": False}).json()
    g = _sign_in("boss@delta.test", made["temporary_password"])
    rr = f"r{review['runs'][SPEC['pilot_questions'][0]]['id']}"
    for method, path in (("post", f"/api/bi/reports/{rid}/refresh"), ("get", f"/api/bi/reports/{rid}/refreshes"), ("get", f"/api/bi/reports/{rid}/pdf"),
                         ("get", f"/api/bi/reports/{rid}/export.xlsx"), ("get", f"/api/bi/reports/{rid}/export.csv?result={rr}"),
                         ("put", f"/api/bi/reports/{rid}"), ("post", f"/api/bi/reports/{rid}/regenerate-section")):
        kw = {"headers": H} if method != "get" else {}
        if method in ("put", "post") and "refresh" not in path:
            kw["json"] = {"spec": review["gen"]["spec"], "section_id": "s1"}
        assert getattr(g, method)(path, **kw).status_code == 404, path


def test_hardening_results_only_viewers_get_no_sql_in_exports(review):
    c, rid = review["c"], review["id"]
    v, vid = _login(c, "bi-pilot-resultsonly@test.local")
    row = next(u for u in c.get("/api/admin/users").json() if u["id"] == vid)
    c.put(f"/api/admin/users/{vid}", headers=H, json={**row, "show_sql": False})
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": vid, "can_edit": False}]})
    out = v.get(f"/api/bi/reports/{rid}").json()
    assert out["values"] and not any(r["contract"].get("sql") for r in out["results"].values())
    pdf = _pdf_text(v.get(f"/api/bi/reports/{rid}/pdf").content)
    xlsx = v.get(f"/api/bi/reports/{rid}/export.xlsx").content
    import openpyxl
    cells = " ".join(str(x.value) for ws in openpyxl.load_workbook(io.BytesIO(xlsx)) for row in ws.iter_rows() for x in row)
    for text in (pdf, cells):
        assert "SELECT" not in text and "FROM invoices" not in text
    assert v.post(f"/api/bi/reports/{rid}/refresh", headers=H).json()["status"] == "ok"    # viewers may refresh what they see


def test_hardening_the_pilot_report_stays_quick(review):
    c, rid = review["c"], review["id"]
    t = time.time()
    c.get(f"/api/bi/reports/{rid}")
    c.post(f"/api/bi/reports/{rid}/refresh", headers=H)
    c.get(f"/api/bi/reports/{rid}/pdf")
    c.get(f"/api/bi/reports/{rid}/export.xlsx")
    took = time.time() - t
    print(f"open + refresh + PDF + Excel of the pilot report: {took:.1f} s")
    assert took < 30
