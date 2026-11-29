"""Governed business measures (app/measures.py).

The rules: only the approved copy of a measure is used - by the AI prompt, report figures and the definitions people see; a change
waits for approval while the approved version stays in force; retired measures are not used; every change is versioned and
audited; with the four-eyes setting on, the person who changed a measure cannot approve it; a ratio or non-additive figure is
never added up, and a balance is not added up over time; open business decisions travel with the measure; companies stay apart."""
import pytest

from tests.conftest import H
from tests.test_platform import ask


def _fmcg(c):
    return next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")


def _prompt(conn_id, q="What is net sales by region?"):
    from app import engine
    from app.db import SessionLocal
    from app.models import Connection
    with SessionLocal() as db:
        return engine.build_prompt(db, db.get(Connection, conn_id), q, [], 1000)[0]


def test_the_fmcg_sample_ships_approved_measures_with_open_decisions(admin):
    c, _, _ = admin
    out = c.get(f"/api/measures/{_fmcg(c)['id']}").json()
    by = {m["key"]: m for m in out["measures"]}
    assert set(by) == {"net_sales", "gross_profit", "gross_margin_pct", "units", "outstanding", "overdue_over_60_days", "collected", "credit_limit",
                       "margin_change_points", "unallocated", "written_off"}
    assert all(m["status"] == "approved" for m in by.values())
    assert by["gross_margin_pct"]["aggregation"] == "ratio" and by["outstanding"]["aggregation"] == "semi_additive"
    assert any("returns" in a["text"] for a in by["net_sales"]["assumptions"])
    p = _prompt(_fmcg(c)["id"])
    assert "## Business measures" in p and "gross_margin_pct (Gross margin %): 100 × total gross profit" in p
    assert "Not yet decided" in p and "credit notes" in p


def test_a_change_waits_for_approval_and_the_approved_version_stays_in_force(admin):
    c, _, _ = admin
    fm = _fmcg(c)
    m = c.post(f"/api/measures/{fm['id']}", headers=H, json={"key": "avg_invoice_value", "name": "Average invoice value", "formula": "Net sales divided by the number of invoices.",
                                                         "aggregation": "ratio", "unit": "currency", "columns": ["avg_invoice"]}).json()
    assert m["status"] == "draft" and m["version"] == 1
    assert "avg_invoice_value" not in _prompt(fm["id"])                       # a draft is not used
    assert c.post(f"/api/measures/item/{m['id']}/approve", headers=H, json={}).json()["status"] == "approved"
    assert "avg_invoice_value (Average invoice value): Net sales divided by the number of invoices." in _prompt(fm["id"])
    changed = c.put(f"/api/measures/item/{m['id']}", headers=H, json={**{k: m[k] for k in ("key", "name", "aggregation", "unit", "columns")},
                                                                    "formula": "Net sales excluding GST divided by the number of invoices.", "note": "clarify GST"}).json()
    assert changed["version"] == 2 and changed["status"] == "draft" and changed["pending_changes"] and changed["approved_version"] == 1
    p = _prompt(fm["id"])
    assert "Net sales divided by the number of invoices." in p and "excluding GST divided" not in p     # v1 stays in force
    c.post(f"/api/measures/item/{m['id']}/approve", headers=H, json={})
    assert "excluding GST divided" in _prompt(fm["id"])
    vs = c.get(f"/api/measures/item/{m['id']}/versions").json()
    assert [(v["version"], v["action"]) for v in vs] == [(2, "approved"), (2, "saved"), (1, "approved"), (1, "saved")] and vs[1]["note"] == "clarify GST"
    c.post(f"/api/measures/item/{m['id']}/retire", headers=H, json={})
    assert "avg_invoice_value" not in _prompt(fm["id"])                       # retired: not used
    assert c.put(f"/api/measures/item/{m['id']}", headers=H, json={**{k: m[k] for k in ("key", "name", "formula", "aggregation", "unit")}}).status_code == 400
    assert c.post(f"/api/measures/item/{m['id']}/restore", headers=H).json()["status"] == "approved"
    acts = {i["action"] for i in c.get("/api/admin/audit").json()["items"]}
    assert {"measure.saved", "measure.approved", "measure.retired", "measure.restored"} <= acts
    c.post(f"/api/measures/item/{m['id']}/retire", headers=H, json={})


def test_validation_and_duplicate_keys(admin):
    c, _, _ = admin
    fm = _fmcg(c)
    bad = lambda **kw: c.post(f"/api/measures/{fm['id']}", headers=H, json={"key": "x_ok", "name": "X", "formula": "f", **kw})   # noqa: E731
    assert bad(key="Net Sales!").status_code == 400
    assert bad(aggregation="sometimes").status_code == 400
    assert bad(formula="").status_code == 400
    assert bad(key="net_sales").status_code == 400 and "already" in bad(key="net_sales").json()["detail"]


def test_four_eyes_approval(admin):
    from tests.test_reports import _login
    c, _, _ = admin
    fm = _fmcg(c)
    c.put("/api/admin/settings", headers=H, json={"measure_four_eyes": True})
    try:
        m = c.post(f"/api/measures/{fm['id']}", headers=H, json={"key": "four_eyes_kpi", "name": "Four eyes", "formula": "f"}).json()
        r = c.post(f"/api/measures/item/{m['id']}/approve", headers=H, json={})
        assert r.status_code == 403 and "Another steward" in r.json()["detail"]
        s, _ = _login(c, "measure-steward@test.local", role="steward")
        assert s.post(f"/api/measures/item/{m['id']}/approve", headers=H, json={}).json()["status"] == "approved"
        c.post(f"/api/measures/item/{m['id']}/retire", headers=H, json={})
    finally:
        c.put("/api/admin/settings", headers=H, json={"measure_four_eyes": False})


def test_only_stewards_of_the_same_company(admin):
    from tests.test_reports import _login
    from tests.test_tenancy import _sign_in
    c, _, _ = admin
    fm = _fmcg(c)
    mid = c.get(f"/api/measures/{fm['id']}").json()["measures"][0]["id"]
    a, _ = _login(c, "measure-analyst@test.local")
    assert a.get(f"/api/measures/{fm['id']}").status_code == 403
    made = c.post("/api/admin/companies", headers=H, json={"name": "Eta Measures Ltd", "admin_email": "boss@eta.test", "admin_name": "Ee Eta", "samples": False}).json()
    g = _sign_in("boss@eta.test", made["temporary_password"])
    assert g.get(f"/api/measures/{fm['id']}").status_code == 404
    assert g.post(f"/api/measures/item/{mid}/approve", headers=H, json={}).status_code == 404
    assert g.get(f"/api/measures/item/{mid}/versions").status_code == 404


def test_answers_carry_their_definitions(admin):
    c, _, model = admin
    run = ask(c, _fmcg(c)["id"], model, "What is net sales and gross margin by channel?")["run"]
    keys = [m["key"] for m in run["measures"]]
    assert keys[:3] == ["net_sales", "gross_profit", "gross_margin_pct"]
    gm = next(m for m in run["measures"] if m["key"] == "gross_margin_pct")
    assert gm["version"] == 1 and gm["assumptions"] and "sql_expression" not in gm                 # viewers get no SQL


def test_reports_follow_the_definitions(admin):
    from app import measures
    from app.db import SessionLocal
    from app.models import Connection
    c, _, model = admin
    fm = _fmcg(c)
    run = ask(c, fm["id"], model, "What is net sales and gross margin by channel?")["run"]
    gen = c.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{run['id']}"], "title": "Definitions check"}).json()
    cols = {m["name"]: m for m in gen["results"][f"r{run['id']}"]["contract"]["columns"]}
    assert cols["gross_margin_pct"]["measure"]["key"] == "gross_margin_pct" and not cols["gross_margin_pct"]["additive"]
    assert cols["net_sales"]["additive"] and cols["net_sales"]["measure"]["version"] == 1
    with SessionLocal() as db:                                              # a balance over time is never added up
        conn_id = db.query(Connection).filter(Connection.name == "Sample: FMCG distribution").first().id
        meta = [{"name": "month", "semantic_type": "time", "additive": False}, {"name": "outstanding", "semantic_type": "currency", "additive": True}]
        assert measures.apply_to_columns(db, [conn_id], meta)[1]["additive"] is False
        meta = [{"name": "region", "semantic_type": "category", "additive": False}, {"name": "outstanding", "semantic_type": "currency", "additive": True}]
        assert measures.apply_to_columns(db, [conn_id], meta)[1]["additive"] is True
    rid = c.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    import pypdfium2
    doc = pypdfium2.PdfDocument(c.get(f"/api/bi/reports/{rid}/pdf").content)
    text = "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    assert "Definitions used" in text and "Gross margin % (definition v1" in text and "Not yet decided" in text
    c.delete(f"/api/reports/{rid}", headers=H)


@pytest.mark.parametrize("name", ["net_sales"])
def test_sample_measures_are_installed_once(admin, name):
    from app import main
    from app.db import SessionLocal
    from app.models import BusinessMeasure
    c, _, _ = admin
    main.add_sample_measures("fmcg_training.json", c.get("/api/auth/me").json()["company"]["id"])
    with SessionLocal() as db:
        assert db.query(BusinessMeasure).filter(BusinessMeasure.connection_id == _fmcg(c)["id"], BusinessMeasure.key == name).count() == 1


def test_a_measure_added_to_the_sample_later_reaches_existing_installations_once(admin):
    """The margin-change measure came after the first eight: an installation that already had the sample gets it on the next start,
    exactly once, and one a steward retired does not come back."""
    from app import main
    from app.db import SessionLocal
    from app.models import BusinessMeasure, BusinessMeasureVersion, Setting
    c, _, _ = admin
    fm = _fmcg(c)
    company = c.get("/api/auth/me").json()["company"]["id"]
    with SessionLocal() as db:                                  # as an installation from before the measure existed
        m = db.query(BusinessMeasure).filter(BusinessMeasure.connection_id == fm["id"], BusinessMeasure.key == "margin_change_points").one()
        db.query(BusinessMeasureVersion).filter(BusinessMeasureVersion.measure_id == m.id).delete()
        db.delete(m)
        db.delete(db.get(Setting, main._sample_flag("measures:fmcg_training.json:margin_change_points", company)))
        db.commit()
    assert "margin_change_points" not in _prompt(fm["id"])
    main.add_sample_measures("fmcg_training.json", company)
    main.add_sample_measures("fmcg_training.json", company)
    rows = [m for m in c.get(f"/api/measures/{fm['id']}").json()["measures"] if m["key"] == "margin_change_points"]
    assert len(rows) == 1 and rows[0]["status"] == "approved"
    p = _prompt(fm["id"], "Which products have declining gross margins?")
    assert "margin_change_points (Gross margin change (points))" in p and "SAME period" in p
    c.post(f"/api/measures/item/{rows[0]['id']}/retire", headers=H, json={})
    main.add_sample_measures("fmcg_training.json", company)
    assert [m["status"] for m in c.get(f"/api/measures/{fm['id']}").json()["measures"] if m["key"] == "margin_change_points"] == ["retired"]
    c.post(f"/api/measures/item/{rows[0]['id']}/restore", headers=H)
