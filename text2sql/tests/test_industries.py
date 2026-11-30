"""Report industries (app/industries.py): the executive report is arranged by the industry's own sections - picked in the
assistant, else the data model's industry, else General business. Administrators change a built-in industry for their company
(a copy that wins, undone by going back to the built-in one) or add their own; other companies never see it."""
import pytest

from tests.conftest import H
from tests.test_bi_pilot import fmcg  # noqa: F401  (fixture)


def _k(question, *cols):
    return {"question": question, "columns": [{"name": c, "semantic_type": "currency"} for c in cols]}


@pytest.mark.parametrize("industry,question,cols,section", [
    ("manufacturing", "What is the scrap rate by production line?", ["scrap_pct"], "quality"),
    ("manufacturing", "What is monthly production output?", ["units_produced"], "production"),
    ("manufacturing", "Which raw materials are below reorder level?", ["stock_qty"], "inventory"),
    ("manufacturing", "What is the cost variance by product?", ["variance"], "costs"),
    ("manufacturing", "What are monthly orders?", ["order_value"], "sales"),
    ("insurance", "What is gross written premium by branch?", ["gwp"], "premiums"),
    ("insurance", "How much was paid in claims each month?", ["claims_paid"], "claims"),
    ("insurance", "What is the combined ratio by line of business?", ["combined_ratio"], "ratios"),
    ("insurance", "Which agents sold the most policies?", ["commission"], "distribution"),
    ("insurance", "What is the 13th month persistency?", ["persistency_pct"], "retention"),
    ("logistics", "What is on-time delivery % by route?", ["otd_pct"], "service"),
    ("logistics", "What is fleet utilisation by vehicle type?", ["utilisation"], "fleet"),
    ("logistics", "How many shipments per lane each month?", ["shipments"], "volume"),
    ("logistics", "What is the freight cost per km?", ["cost_per_km"], "costs"),
    ("saas", "What is MRR by plan?", ["mrr"], "revenue"),
    ("saas", "What is monthly logo churn?", ["churned_customers"], "retention"),
    ("saas", "How many trials converted to paid?", ["conversion_rate"], "acquisition"),
    ("saas", "What are daily active users?", ["dau"], "usage"),
    ("saas", "What is LTV to CAC by segment?", ["ltv"], "unit_economics"),
    ("healthcare", "What is bed occupancy by ward?", ["occupancy_pct"], "capacity"),
    ("healthcare", "How many admissions per department each month?", ["admissions"], "volume"),
    ("healthcare", "What is the 30-day readmission rate?", ["readmission_rate"], "quality"),
    ("healthcare", "Which TPAs have the most claims pending?", ["pending_amount"], "receivables"),
    ("healthcare", "What is revenue by speciality?", ["revenue"], "revenue"),
    ("retail", "What are sales by store?", ["net_sales"], "sales"),
    ("retail", "How much markdown was taken by category?", ["markdown"], "margins"),
    ("retail", "Which items have the lowest days of cover?", ["days_of_cover"], "inventory"),
    ("retail", "How many repeat loyalty members visited?", ["members"], "customers"),
    ("distribution", "What is outstanding receivables by ageing bucket?", ["outstanding"], "receivables"),
    ("distribution", "Which products have declining gross margins?", ["margin_pct_may_jul"], "profitability"),
    ("general", "What is revenue by month?", ["revenue"], "sales"),
])
def test_each_industry_places_answers_in_its_own_sections(industry, question, cols, section):
    from app import industries
    assert industries.section_of(industries.BUILT_IN[industry], _k(question, *cols))["key"] == section


def test_the_library_has_the_industries_and_each_is_valid():
    from app import industries
    assert set(industries.BUILT_IN) == {"general", "distribution", "manufacturing", "insurance", "logistics", "saas", "healthcare", "retail"}
    for key, ind in industries.BUILT_IN.items():
        assert industries.clean(ind)["sections"] == ind["sections"], key          # every built-in passes the same checks as an admin's
        assert sum(s["fallback"] for s in ind["sections"]) == 1 and len(ind["sections"]) <= 8


def _titles(gen):
    return [s["title"] for s in gen["spec"]["sections"] if s["role"] == "main"]


def test_the_report_follows_the_chosen_industry_else_the_data_models(fmcg):  # noqa: F811
    c, runs = fmcg["c"], fmcg["runs"]
    ids = [f"r{r['id']}" for r in runs.values()]
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": ids, "layout": "executive", "industry": "retail"}).json()
    assert gen["valid"] and gen["spec"]["industry"] == "retail"
    assert "Retail KPIs" in _titles(gen) and "Sales, footfall and baskets" in _titles(gen) and "Margins and markdowns" in _titles(gen)
    auto = c.post("/api/bi/generate", headers=H, json={"result_ids": ids, "layout": "executive"}).json()
    assert auto["spec"]["industry"] == "distribution" and "Receivables and collections" in _titles(auto)    # the sample's own
    assert next(x for x in c.get("/api/bi/options").json()["industries"])["key"] == "general"


def test_administrators_change_add_and_reset_industries(fmcg):  # noqa: F811
    from tests.test_reports import _login
    from tests.test_tenancy import _sign_in
    c, runs = fmcg["c"], fmcg["runs"]
    lib = {i["key"]: i for i in c.get("/api/industries").json()["industries"]}
    assert len(lib) == 8 and "Sample: FMCG distribution" in lib["distribution"]["used_by"]
    mine = {**lib["distribution"], "sections": [{**s, "title": "Debtors" if s["key"] == "receivables" else s["title"]}
                                                for s in lib["distribution"]["sections"]]}
    out = c.put("/api/industries/distribution", headers=H, json=mine).json()
    assert next(i for i in out["industries"] if i["key"] == "distribution")["changed"]
    ids = [f"r{r['id']}" for r in runs.values()]
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": ids, "layout": "executive"}).json()
    assert "Debtors" in _titles(gen)                                                 # the company's copy wins
    other = c.post("/api/admin/companies", headers=H, json={"name": "Kappa Industries Ltd", "admin_email": "boss@kappa.test",
                                                            "admin_name": "Ka Kappa", "samples": False}).json()
    k = _sign_in("boss@kappa.test", other["temporary_password"])
    theirs = {i["key"]: i for i in k.get("/api/industries").json()["industries"]}
    assert theirs["distribution"]["sections"][2]["title"] == "Receivables and collections" and not theirs["distribution"]["changed"]
    c.delete("/api/industries/distribution", headers=H)
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": ids, "layout": "executive"}).json()
    assert "Receivables and collections" in _titles(gen)                             # back to the built-in one
    pharma = {"name": "Pharma distribution", "kpi_title": "Pharma KPIs", "kpi_words": ["net sales"],
              "sections": [{"title": "Sales", "words": ["sales"], "fallback": True}, {"title": "Expiry and returns", "words": ["expiry", "return"]}]}
    assert c.put("/api/industries/pharma", headers=H, json=pharma).status_code == 200
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": ids, "layout": "executive", "industry": "pharma"}).json()
    assert "Pharma KPIs" in _titles(gen) and gen["spec"]["industry"] == "pharma"
    assert c.put("/api/industries/Bad Key", headers=H, json=pharma).status_code == 400
    assert c.put("/api/industries/empty", headers=H, json={"name": "Empty", "sections": []}).status_code == 400
    assert k.get("/api/industries").json()["industries"] and "pharma" not in {i["key"] for i in k.get("/api/industries").json()["industries"]}
    assert k.delete("/api/industries/pharma", headers=H).status_code == 404         # another company's industry
    a, _ = _login(c, "industry-analyst@test.local")
    assert a.get("/api/industries").status_code == 403 and a.put("/api/industries/pharma", headers=H, json=pharma).status_code == 403
    c.delete("/api/industries/pharma", headers=H)
    acts = {i["action"] for i in c.get("/api/admin/audit").json()["items"]}
    assert {"industry.saved", "industry.reset", "industry.deleted"} <= acts


def test_existing_installations_get_their_samples_industries_once(admin):
    from app import main
    from app.db import SessionLocal
    from app.models import Connection, Setting
    with SessionLocal() as db:
        conn = db.query(Connection).filter(Connection.name == "Sample: FMCG distribution").first()
        conn.industry = None
        s = db.get(Setting, "sample_industries:v1")
        if s:
            db.delete(s)
        db.commit()
        cid = conn.id
    main.set_sample_industries()
    with SessionLocal() as db:
        assert db.get(Connection, cid).industry == "distribution"
        db.get(Connection, cid).industry = "retail"                                   # a change made after the upgrade stays
        db.commit()
    main.set_sample_industries()
    with SessionLocal() as db:
        assert db.get(Connection, cid).industry == "retail"
        db.get(Connection, cid).industry = "distribution"
        db.commit()
