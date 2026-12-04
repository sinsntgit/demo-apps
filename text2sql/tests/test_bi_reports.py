"""AI Powered BI Assistant, step 3: saved reports.

The rules: a report's queries are copied on the server from the saver's own answers (never from the browser); every viewer
gets them re-run with their own access; only editors save, every save is checked and becomes a version, earlier versions can
be restored; regenerating a section does not save; designer-only actions refuse these reports; companies stay apart."""
import pytest

from tests.conftest import H
from tests.test_platform import ask
from tests.test_reports import _login


@pytest.fixture(scope="module")
def saved(admin):
    client, conn, model = admin
    a = ask(client, conn, model, "revenue by region")["run"]
    b = ask(client, conn, model, "revenue by month")["run"]
    gen = client.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{a['id']}", f"r{b['id']}"], "title": "Saved review"}).json()
    assert gen["valid"], gen["errors"]
    rid = client.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    return {"client": client, "conn": conn, "model": model, "a": a, "b": b, "id": rid, "gen": gen}


def test_save_list_and_reopen(saved):
    c, rid, a = saved["client"], saved["id"], saved["a"]
    listed = next(r for r in c.get("/api/reports").json() if r["id"] == rid)
    assert listed["kind"] == "bi" and listed["version"] == 1 and listed["title"] == "Saved review"
    out = c.get(f"/api/bi/reports/{rid}").json()
    assert out["report"]["version"] == 1 and out["report"]["can_edit"] and out["valid"]
    assert out["values"]["kpi_1"]["value"] == pytest.approx(sum(r[1] for r in a["rows"]))
    from app.db import SessionLocal
    from app.models import QueryRun, Report
    with SessionLocal() as db:
        r = db.get(Report, rid)
        assert r.sources[f"r{a['id']}"]["sql"] == db.get(QueryRun, a["id"]).final_sql       # copied on the server


def test_sources_only_from_your_own_answers(saved):
    c, a = saved["client"], saved["a"]
    other, _ = _login(c, "bi-saver@test.local")
    r = other.post("/api/bi/reports", headers=H, json={"spec": saved["gen"]["spec"], "result_ids": [f"r{a['id']}"]})
    assert r.status_code == 400 and "not found among your questions" in r.json()["detail"]
    spec = {**saved["gen"]["spec"], "sql": "DELETE FROM orders"}          # SQL sent by a browser is ignored, never stored
    r = c.post("/api/bi/reports", headers=H, json={"spec": spec, "result_ids": list(saved["gen"]["results"])})
    assert r.status_code == 200
    only_one = c.post("/api/bi/reports", headers=H, json={"spec": saved["gen"]["spec"], "result_ids": [f"r{a['id']}"]})
    assert only_one.status_code == 400 and "was not selected" in only_one.json()["detail"]   # parts using an unselected answer
    from app.db import SessionLocal
    from app.models import Report
    with SessionLocal() as db:
        stored = db.get(Report, r.json()["id"])
        assert "DELETE" not in str(stored.spec) and "DELETE" not in str(stored.sources)
    c.delete(f"/api/reports/{r.json()['id']}", headers=H)


def test_viewers_get_their_own_access(saved):
    c, rid, conn, a = saved["client"], saved["id"], saved["conn"], saved["a"]
    v, vid = _login(c, "bi-viewer@test.local")
    assert v.get(f"/api/bi/reports/{rid}").status_code == 404                      # not shared yet
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": vid, "can_edit": False}]})
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": conn, "table_name": "customers", "condition": "region = 'North'",
                                                       "scope": "user", "user_id": vid}).json()["id"]
    try:
        out = v.get(f"/api/bi/reports/{rid}").json()
        north = next(r[1] for r in a["rows"] if r[0] == "North")
        assert out["values"]["kpi_1"]["value"] == pytest.approx(north)          # the viewer's filter applies
        assert not out["report"]["can_edit"]
        assert v.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": out["spec"]}).status_code == 403
        assert v.post(f"/api/bi/reports/{rid}/versions/1/restore", headers=H).status_code == 403
        dup = v.post(f"/api/bi/reports/{rid}/duplicate", headers=H).json()["id"]     # a viewer may copy it for themselves
        mine = v.get(f"/api/bi/reports/{dup}").json()
        assert mine["report"]["is_owner"] and mine["report"]["version"] == 1 and mine["values"]["kpi_1"]["value"] == pytest.approx(north)
        v.delete(f"/api/reports/{dup}", headers=H)
    finally:
        c.delete(f"/api/admin/filters/{f}", headers=H)
    c.put(f"/api/connections/{conn}/access", headers=H, json={"user_ids": []})
    cc = next(x for x in c.get("/api/connections").json() if x["id"] == conn)
    c.put(f"/api/connections/{conn}", headers=H, json={**cc, "restricted": True})
    try:
        out = v.get(f"/api/bi/reports/{rid}").json()                          # no access to the data model: nothing of it shown
        assert out["results"] == {} and any("do not have access" in w for w in out["warnings"])
        assert not [c for s in out["spec"]["sections"] for c in s["components"] if c.get("data")]
    finally:
        c.put(f"/api/connections/{conn}", headers=H, json={**cc, "restricted": False})


def test_edit_versions_and_restore(saved):
    c, rid = saved["client"], saved["id"]
    out = c.get(f"/api/bi/reports/{rid}").json()
    spec = out["spec"]
    spec["title"] = "Saved review - edited"
    comp = next(x for s in spec["sections"] for x in s["components"] if x["type"] == "bar_chart")
    comp["type"], comp["data"] = "donut_chart", {"result_id": comp["data"]["result_id"], "category_column": "region", "value_column": "revenue"}
    out = c.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": spec, "note": "donut instead of bars"}).json()
    assert out["report"]["version"] == 2 and out["spec"]["title"] == "Saved review - edited"
    bad = c.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": {**spec, "sections": [{"section_id": "x", "title": "x", "components": [
        {"component_id": "l", "type": "line_chart", "data": {"result_id": comp["data"]["result_id"], "x_column": "region", "series": ["revenue"]}}]}]}})
    assert bad.status_code == 400 and "needs time" in bad.json()["detail"]
    assert c.get(f"/api/bi/reports/{rid}").json()["report"]["version"] == 2      # the refused save changed nothing
    vs = c.get(f"/api/bi/reports/{rid}/versions").json()
    assert [v["version"] for v in vs] == [2, 1] and vs[0]["note"] == "donut instead of bars" and vs[0]["current"]
    out = c.post(f"/api/bi/reports/{rid}/versions/1/restore", headers=H).json()
    assert out["report"]["version"] == 3 and out["spec"]["title"] == "Saved review"
    assert [v["version"] for v in c.get(f"/api/bi/reports/{rid}/versions").json()] == [3, 2, 1]
    audit = c.get("/api/admin/audit", params={"action": "bi.report_restored"}).json()["items"]
    assert audit and f"report #{rid}" in audit[0]["detail"]


def test_regenerate_a_section_without_saving(saved):
    c, rid = saved["client"], saved["id"]
    out = c.get(f"/api/bi/reports/{rid}").json()
    spec, version = out["spec"], out["report"]["version"]
    sec = next(s for s in spec["sections"] if not s["section_id"].startswith("computed_"))
    new = c.post(f"/api/bi/reports/{rid}/regenerate-section", headers=H, json={"section_id": sec["section_id"], "spec": spec}).json()
    comps = new["section"]["components"]
    assert comps and new["section"]["section_id"] == sec["section_id"]
    ids = {x["component_id"] for x in comps}
    others = {x["component_id"] for s in spec["sections"] if s is not sec for x in s["components"]}
    assert not ids & others                                                       # no clash with the rest of the report
    for x in comps:
        for it in x.get("items", []):
            assert all(e in ids or e.startswith("r") for e in it["evidence"])     # evidence still points at real parts
    assert c.get(f"/api/bi/reports/{rid}").json()["report"]["version"] == version  # nothing saved


def test_designer_actions_refuse_ai_reports_and_companies_stay_apart(saved):
    c, rid = saved["client"], saved["id"]
    for method, path in (("get", f"/api/reports/{rid}/pdf"), ("get", f"/api/reports/{rid}/render"), ("get", f"/api/reports/{rid}/pptx")):
        r = getattr(c, method)(path)
        assert r.status_code == 400 and "AI Powered BI Assistant" in r.json()["detail"], path
    r = c.put(f"/api/reports/{rid}", headers=H, json={"title": "x", "components": []})
    assert r.status_code == 400
    from tests.test_tenancy import _sign_in
    made = c.post("/api/admin/companies", headers=H, json={"name": "Gamma BI Ltd", "admin_email": "boss@gamma.test", "admin_name": "Gi Gamma", "samples": False}).json()
    g = _sign_in("boss@gamma.test", made["temporary_password"])
    assert g.get(f"/api/bi/reports/{rid}").status_code == 404
    assert g.post(f"/api/bi/reports/{rid}/duplicate", headers=H).status_code == 404
    assert g.get(f"/api/bi/reports/{rid}/versions").status_code == 404


def _computed(out):
    return [it for s in out["spec"]["sections"] for c in s["components"] if c["component_id"] == "computed_key_figures" for it in c["items"]]


def test_key_figures_are_recomputed_for_each_viewer_and_cannot_be_faked(saved):
    c, rid, conn = saved["client"], saved["id"], saved["conn"]
    mine = " ".join(it["text"] for it in _computed(c.get(f"/api/bi/reports/{rid}").json()))
    assert "South has the highest revenue" in mine
    v, vid = _login(c, "bi-keyfig@test.local")
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": vid, "can_edit": True}]})
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": conn, "table_name": "customers", "condition": "region = 'North'",
                                                       "scope": "user", "user_id": vid}).json()["id"]
    try:
        theirs = " ".join(it["text"] for it in _computed(v.get(f"/api/bi/reports/{rid}").json()))
        assert theirs and "South" not in theirs and "North" in theirs                     # their own data, not the saver's text
        out = v.get(f"/api/bi/reports/{rid}").json()
        spec = out["spec"]
        for s in spec["sections"]:
            for comp in s["components"]:
                for it in comp.get("items", []):
                    if comp["component_id"] == "computed_key_figures":
                        it["text"] = "Revenue tripled this year."                      # tampering with a computed figure
                    else:
                        it["text"], it["source"] = "Profit is 99% of revenue.", "computed"   # claiming to be computed
        saved_out = v.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": spec}).json()
        texts = [it for s in saved_out["spec"]["sections"] for comp in s["components"] for it in comp.get("items", [])]
        assert not any(it["text"] == "Revenue tripled this year." for it in texts)
        assert all(it["source"] == "user" for it in texts if it["text"] == "Profit is 99% of revenue.")
        assert any(it["source"] == "computed" for it in texts)
    finally:
        c.delete(f"/api/admin/filters/{f}", headers=H)


def test_delete_a_saved_report_removes_everything(saved):
    """Owner deletes an AI report: gone for everyone, versions and refresh history removed; others cannot delete it."""
    c, a = saved["client"], saved["a"]
    gen = saved["gen"]
    rid = c.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    assert c.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": gen["spec"]}).status_code == 200      # a second version
    c.post(f"/api/bi/reports/{rid}/refresh", headers=H)
    viewer, vid = _login(c, "bi-deleter@test.local")
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": vid, "can_edit": False}]})
    assert viewer.delete(f"/api/reports/{rid}", headers=H).status_code == 403          # a viewer cannot delete it
    assert c.delete(f"/api/reports/{rid}", headers=H).status_code == 200
    assert c.get(f"/api/bi/reports/{rid}").status_code == 404
    assert viewer.get(f"/api/bi/reports/{rid}").status_code == 404
    from app.db import SessionLocal
    from app.models import ReportRefresh, ReportVersion
    with SessionLocal() as db:
        assert db.query(ReportVersion).filter_by(report_id=rid).count() == 0
        assert db.query(ReportRefresh).filter_by(report_id=rid).count() == 0
    assert c.delete(f"/api/reports/{rid}", headers=H).status_code == 404
