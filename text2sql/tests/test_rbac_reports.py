"""Access control on AI reports and on answers that do not read the filtered table.

Found by the owner: a person limited to the North region saw the whole company's sales in an AI report, because the filter
was on customers and the sales questions read invoices and invoice lines; and statements written by the AI with the
company's totals were shown to them unchanged. Now a filter also narrows every table that refers to the filtered table (by a
confirmed or suggested join, or a column named like its key; never a rejected join; lookup tables are not narrowed), and
statements whose figures do not match the viewer's own data are hidden. A person without access to the data model gets
no figures at all."""
import io
import json
from collections import defaultdict

import pytest

from tests.conftest import H
from tests.test_bi_pilot import _csv, _open_items, _pdf_text, _sales, fmcg  # noqa: F401
from tests.test_platform import ask


@pytest.fixture(scope="module")
def setup(fmcg):  # noqa: F811
    from tests.test_reports import _login
    c, runs, conn = fmcg["c"], fmcg["runs"], fmcg["conn"]
    c.put("/api/admin/settings", headers=H, json={"bi_ai_sees_totals": True})       # the AI writes a total into a statement
    try:
        gen = c.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{r['id']}" for r in runs.values()], "template": "cfo_review",
                                                           "audience": "CFO"}).json()
    finally:
        c.put("/api/admin/settings", headers=H, json={"bi_ai_sees_totals": False})
    rid = c.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    no, no_id = _login(c, "rbac-none@test.local")
    north, north_id = _login(c, "rbac-north@test.local")
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": no_id, "can_edit": True},
                                                                    {"scope": "user", "user_id": north_id, "can_edit": False}]})
    fm = next(x for x in c.get("/api/connections").json() if x["id"] == conn["id"])
    c.put(f"/api/connections/{conn['id']}", headers=H, json={**fm, "restricted": True})
    c.put(f"/api/connections/{conn['id']}/access", headers=H, json={"user_ids": [north_id]})
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": conn["id"], "table_name": "customers", "condition": "region = 'North'",
                                                       "scope": "user", "user_id": north_id}).json()
    yield {**fmcg, "rid": rid, "no": no, "north": north, "gen": gen}
    c.delete(f"/api/admin/filters/{f['id']}", headers=H)
    c.put(f"/api/connections/{conn['id']}", headers=H, json={**fm, "restricted": False})


def _north():
    return {x["customer_id"] for x in _csv("customers") if x["region"] == "North"}


def test_a_filtered_viewer_sees_only_their_figures_in_an_ai_report(setup):
    c, north, rid = setup["c"], setup["north"], setup["rid"]
    mine, theirs = c.get(f"/api/bi/reports/{rid}").json(), north.get(f"/api/bi/reports/{rid}").json()
    latest = max(x[0] for x in _sales())[:7]
    want = sum(x[3] for x in _sales() if x[0][:7] == latest and x[1] in _north())
    kpi = next(k for k, v in theirs["values"].items() if k.startswith("x_kpi") and "net sales" in next(
        cc["title"].lower() for s in theirs["spec"]["sections"] for cc in s["components"] if cc["component_id"] == k))
    assert theirs["values"][kpi]["value"] == pytest.approx(want, rel=1e-9) != mine["values"][kpi]["value"]
    out = sum(x[2] for x in _open_items() if x[0] in _north())
    total = next(v for k, v in theirs["values"].items() if k.startswith("x_kpi") and "outstanding" in json.dumps(
        [cc for s in theirs["spec"]["sections"] for cc in s["components"] if cc["component_id"] == k]).lower())
    assert total["value"] == pytest.approx(out, abs=1)
    company = sum(x[3] for x in _sales())
    assert f"{company:,.2f}" in json.dumps(mine["spec"])                      # the AI wrote the company total for the owner
    assert f"{company:,.2f}" not in json.dumps(theirs["spec"])                 # ... and the North viewer never sees it
    assert any("hidden" in w for w in theirs["warnings"])
    for path in ("pdf", "pptx", "export.xlsx"):
        assert north.get(f"/api/bi/reports/{rid}/{path}").status_code == 200
    text = _pdf_text(north.get(f"/api/bi/reports/{rid}/pdf").content)
    assert f"{company:,.2f}" not in text and "1,106,834,809" not in text


def test_a_viewer_without_access_gets_no_figures(setup):
    no, rid = setup["no"], setup["rid"]
    out = no.get(f"/api/bi/reports/{rid}").json()
    assert out["results"] == {} and out["values"] == {} and len(out["problems"]) == 6
    for path in ("pdf", "pptx"):
        assert no.get(f"/api/bi/reports/{rid}/{path}").status_code == 400          # nothing they can see: no file
    import openpyxl
    r = no.get(f"/api/bi/reports/{rid}/export.xlsx")
    if r.status_code == 200:
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        assert wb.sheetnames == ["About"]
    assert no.get(f"/api/reports/{rid}/snapshots").status_code == 403


def test_asking_follows_the_filter_to_tables_that_refer_to_it(setup):
    c, north, conn, model = setup["c"], setup["north"], setup["conn"], setup["model"]
    run = ask(north, conn["id"], model, "What is monthly net sales?")["run"]
    assert sum(r[1] for r in run["rows"]) == pytest.approx(sum(x[3] for x in _sales() if x[1] in _north()), rel=1e-9)
    run = ask(north, conn["id"], model, "What is sales by product category?")["run"]       # products is a lookup: not narrowed
    assert len(run["rows"]) == 6
    admin = ask(c, conn["id"], model, "What is monthly net sales?")["run"]
    assert sum(r[1] for r in admin["rows"]) == pytest.approx(sum(x[3] for x in _sales()), rel=1e-9)   # administrators are not filtered


def test_linked_filters_follow_keys_but_not_rejected_joins_or_lookups(setup):
    from types import SimpleNamespace
    from app import rowfilter
    from app.db import SessionLocal
    from app.models import Connection, GraphEdge
    u = SimpleNamespace(id=1, email="x@y", name="X", role="analyst")
    with SessionLocal() as db:
        conn = db.query(Connection).filter(Connection.name == "Sample: FMCG distribution").first()
        f = SimpleNamespace(id=7, table_name="customers", condition="region = 'North'")
        reach = {x.table_name: x for x in rowfilter.linked_filters(db, conn, [f], u)}
        assert {"invoices", "invoice_lines", "credit_notes", "credit_note_lines", "receipts", "payments", "debit_notes", "write_offs"} <= set(reach)
        assert "products" not in reach and all(x.id == 7 for x in reach.values())
        e = GraphEdge(company_id=conn.company_id, left_connection_id=conn.id, right_connection_id=conn.id, left_table="write_offs",
                      left_columns=["invoice_no"], right_table="invoices", right_columns=["invoice_no"], kind="join", origin="steward",
                      status="rejected", confidence=1.0)
        db.add(e)
        db.commit()
        try:
            assert "write_offs" not in {x.table_name for x in rowfilter.linked_filters(db, conn, [f], u)}   # a steward said no
        finally:
            db.delete(e)
            db.commit()


def test_administrators_see_which_tables_a_filter_also_narrows(setup):
    c, conn = setup["c"], setup["conn"]
    out = c.get("/api/admin/access").json()
    f = next(x for x in next(cc for cc in out["connections"] if cc["id"] == conn["id"])["filters"] if x["condition"] == "region = 'North'")
    assert {"invoices", "invoice_lines", "payments", "write_offs"} <= set(f["also_narrows"]) and "products" not in f["also_narrows"]


def test_a_filter_on_a_dimension_reaches_the_facts_of_a_star_schema(admin):
    """The owner's case: an insurance data model with region in dim_geography; customers point to a geography and policies to a
    customer. A filter "region = 'North'" on dim_geography must narrow a question that reads only fact_policy."""
    from tests.test_reports import _login
    from app import engine
    from app.db import SessionLocal
    from app.deps import get_settings
    from app.models import Connection, User
    c, _, _ = admin
    conn = c.post("/api/connections", headers=H, json={"name": "Star insurance", "db_type": "files", "config": {}}).json()
    files = {
        "dim_geography.csv": b"geography_id,region,state\nG1,North,Punjab\nG2,South,Kerala\nG3,North,Delhi\n",
        "dim_customer.csv": b"customer_id,customer_name,geography_id\nC1,Asha,G1\nC2,Bala,G2\nC3,Chitra,G3\nC4,Dev,G2\n",
        "fact_policy.csv": b"policy_no,customer_id,net_premium_inr\nP1,C1,100\nP2,C2,200\nP3,C3,300\nP4,C4,400\nP5,C1,50\n",
    }
    c.post(f"/api/connections/{conn['id']}/files", headers=H, files=[("uploads", (n, b, "text/csv")) for n, b in files.items()])
    c.post(f"/api/connections/{conn['id']}/sync", headers=H)
    north, nid = _login(c, "star-north@test.local")
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": conn["id"], "table_name": "dim_geography", "condition": "region = 'North'",
                                                       "scope": "user", "user_id": nid}).json()
    try:
        with SessionLocal() as db:
            cn, u = db.get(Connection, conn["id"]), db.query(User).get(nid)
            cfg = get_settings(db, u.company_id)
            rows = engine.run_sql(db, cn, "SELECT SUM(net_premium_inr) AS gwp FROM fact_policy", cfg, u)["rows"]
            assert rows[0][0] == 450                                     # P1 + P3 + P5: North customers only, though no dimension is read
            rows = engine.run_sql(db, cn, "SELECT COUNT(*) FROM dim_customer", cfg, u)["rows"]
            assert rows[0][0] == 2
        reach = next(x for x in next(cc for cc in c.get("/api/admin/access").json()["connections"] if cc["id"] == conn["id"])["filters"])
        assert set(reach["also_narrows"]) == {"dim_customer", "fact_policy"}
    finally:
        c.delete(f"/api/admin/filters/{f['id']}", headers=H)
        c.delete(f"/api/connections/{conn['id']}", headers=H)


def test_results_only_readers_get_no_definitions_in_ai_reports(setup):
    from tests.test_reports import _login
    c, rid, conn = setup["c"], setup["rid"], setup["conn"]
    r, uid = _login(c, "rbac-resultsonly@test.local")
    row = next(u for u in c.get("/api/admin/users").json() if u["id"] == uid)
    c.put(f"/api/admin/users/{uid}", headers=H, json={**row, "show_sql": False})
    c.put(f"/api/connections/{conn['id']}/access", headers=H, json={"user_ids": [uid] + [u["id"] for u in c.get("/api/admin/users").json()
                                                                                           if u["email"] == "rbac-north@test.local"]})
    shares = [{"scope": "user", "user_id": uid, "can_edit": False}]
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": shares})
    out = r.get(f"/api/bi/reports/{rid}").json()
    assert out["results"] and not any("measure" in m for k in out["results"].values() for m in k["contract"]["columns"])
    assert "Definitions used" not in _pdf_text(r.get(f"/api/bi/reports/{rid}/pdf").content)
    assert "Definitions used" in _pdf_text(c.get(f"/api/bi/reports/{rid}/pdf").content)            # the owner still gets them
