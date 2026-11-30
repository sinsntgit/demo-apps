"""Drill-through (part E): from a figure of a grouped answer to the records behind it. The records are the answer's own SQL
rewritten - never AI-written - and run with the viewer's access: the read-only guard, data filters and masking apply. The
records add up to the figure; a filtered person never sees another region's records; masked columns stay masked; only the
person who asked (or someone the chat is shared with) can drill; answers that list records or combine data models cannot."""
import pytest

from tests.conftest import H
from tests.test_bi_pilot import _csv, _f
from tests.test_platform import ask

SQL = """SELECT c.customer_name, c.region, SUM(i.net_amount) AS net, COUNT(*) AS invoices
FROM invoices i JOIN customers c ON c.customer_id = i.customer_id
WHERE i.status = 'Issued' AND i.invoice_date >= '2026-10-01'
GROUP BY c.customer_name, c.region ORDER BY net DESC"""


@pytest.fixture(scope="module")
def setup(admin):
    c, _, model = admin
    fm = next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")
    run = ask(c, fm["id"], model, "What is net sales by region?")["run"]
    run = c.post(f"/api/chat/runs/{run['id']}/execute", headers=H, json={"sql": SQL}).json()
    assert run["status"] == "success" and run["can_drill"]
    return c, fm, model, run


def test_the_records_add_up_to_the_figure(setup):
    c, fm, _, run = setup
    top = run["rows"][0]
    out = c.post(f"/api/chat/runs/{run['id']}/drill", headers=H, json={"values": top}).json()
    cols = [x["name"] for x in out["columns"]]
    assert {"invoice_no", "invoice_date", "net_amount", "customer_name", "region"} <= set(cols)
    rows = [dict(zip(cols, r)) for r in out["rows"]]
    assert len(rows) == top[3] and sum(r["net_amount"] for r in rows) == pytest.approx(top[2], rel=1e-9)
    assert all(r["customer_name"] == top[0] and r["status"] == "Issued" and str(r["invoice_date"]) >= "2026-10-01" for r in rows)
    assert "SELECT" in out["sql"] and "LIMIT" in out["sql"].upper()
    cust = next(x for x in _csv("customers") if x["customer_name"] == top[0])
    want = [i for i in _csv("invoices") if i["customer_id"] == cust["customer_id"] and i["status"] == "Issued" and i["invoice_date"] >= "2026-10-01"]
    assert len(want) == len(rows) and sum(_f(i["net_amount"]) for i in want) == pytest.approx(top[2], rel=1e-9)


def test_grouped_sample_answers_with_ctes_drill_too(setup):
    c, fm, model, _ = setup
    run = ask(c, fm["id"], model, "What is net sales by region?")["run"]              # a CTE of sales and credit notes
    north = next(r for r in run["rows"] if r[0] == "North")
    out = c.post(f"/api/chat/runs/{run['id']}/drill", headers=H, json={"values": north}).json()
    assert out["row_count"] == 500 and out["more"]                                          # capped, and says so
    region = [x["name"] for x in out["columns"]].index("region")
    assert {r[region] for r in out["rows"]} == {"North"}


def test_data_filters_and_masking_apply(setup):
    from tests.test_reports import _login
    c, fm, model, _ = setup
    v, vid = _login(c, "drill-north@test.local")
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": fm["id"], "table_name": "customers", "condition": "region = 'North'",
                                                       "scope": "user", "user_id": vid}).json()["id"]
    conn = fm
    try:
        mine = ask(v, fm["id"], model, "What is net sales by region?")["run"]
        assert [r[0] for r in mine["rows"]] == ["North"]
        south = c.post(f"/api/chat/runs/{mine['id']}/drill", headers=H, json={"values": ["South", 1.0]})
        assert south.status_code == 404                                                     # someone else's answer
        out = v.post(f"/api/chat/runs/{mine['id']}/drill", headers=H, json={"values": ["South", 1.0]}).json()
        assert out["rows"] == [] and out["filters"] == 1                                    # the filter applies to the records
        c.put(f"/api/connections/{fm['id']}", headers=H, json={**conn, "masked_columns": ["net_amount"]})
        out = v.post(f"/api/chat/runs/{mine['id']}/drill", headers=H, json={"values": mine["rows"][0]}).json()
        i = [x["name"] for x in out["columns"]].index("net_amount")
        assert out["rows"] and {r[i] for r in out["rows"]} == {"••••••"}
    finally:
        c.delete(f"/api/admin/filters/{f}", headers=H)
        c.put(f"/api/connections/{fm['id']}", headers=H, json={**conn, "masked_columns": conn.get("masked_columns") or []})


def test_what_cannot_be_drilled(setup):
    c, fm, model, _ = setup
    run = ask(c, fm["id"], model, "What is net sales by region?")["run"]                # its own answer: editing SQL changes it
    listing = c.post(f"/api/chat/runs/{run['id']}/execute", headers=H, json={"sql": "SELECT invoice_no, net_amount FROM invoices LIMIT 5"}).json()
    assert not listing["can_drill"]
    r = c.post(f"/api/chat/runs/{listing['id']}/drill", headers=H, json={"values": listing["rows"][0]})
    assert r.status_code == 400 and "already lists records" in r.json()["detail"]
    hidden = c.post(f"/api/chat/runs/{run['id']}/execute", headers=H, json={"sql": "SELECT SUM(net_amount) AS s FROM invoices GROUP BY customer_id"}).json()
    r = c.post(f"/api/chat/runs/{hidden['id']}/drill", headers=H, json={"values": hidden["rows"][0]})
    assert r.status_code == 400 and "does not show" in r.json()["detail"]
    assert c.post(f"/api/chat/runs/{hidden['id']}/drill", headers=H, json={"values": [1, 2, 3]}).status_code == 400


def test_hostile_values_stay_values(setup):
    c, _, _, run = setup
    out = c.post(f"/api/chat/runs/{run['id']}/drill", headers=H, json={"values": ["x' OR '1'='1", "North'; DROP TABLE invoices; --", 1, 1]})
    assert out.status_code == 200 and out.json()["rows"] == [], out.text
    again = c.post(f"/api/chat/runs/{run['id']}/drill", headers=H, json={"values": run["rows"][0]}).json()
    assert again["rows"]                                                                    # nothing was changed
