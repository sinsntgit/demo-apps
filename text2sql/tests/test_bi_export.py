"""AI based Business Intelligence Assistant, step 4: refresh with change reporting and history; PDF and table exports.

The rules: a refresh re-runs every answer for the viewer and says plainly what failed or changed at the source, without
changing the saved layout; every refresh is kept; the PDF and the tables hold the viewer's own figures and say how fresh
they are; exports are audited."""
import io

import pytest

from tests.conftest import H
from tests.test_platform import ask
from tests.test_reports import _login


@pytest.fixture(scope="module")
def rep(admin):
    client, conn, model = admin
    a = ask(client, conn, model, "revenue by region")["run"]
    b = ask(client, conn, model, "revenue by month")["run"]
    gen = client.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{a['id']}", f"r{b['id']}"], "title": "Export review"}).json()
    rid = client.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    return {"c": client, "conn": conn, "a": a, "b": b, "id": rid, "ra": f"r{a['id']}", "rb": f"r{b['id']}"}


def _pdf_text(content: bytes) -> str:
    import pypdfium2
    doc = pypdfium2.PdfDocument(content)
    return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))


def test_refresh_is_recorded(rep):
    c, rid = rep["c"], rep["id"]
    out = c.post(f"/api/bi/reports/{rid}/refresh", headers=H).json()
    assert out["status"] == "ok" and out["changes"] == [] and out["problems"] == []
    hist = c.get(f"/api/bi/reports/{rid}/refreshes").json()
    assert hist[0]["status"] == "ok" and hist[0]["details"]["answers"] == 2 and hist[0]["by"]
    assert any(f"report #{rid}: ok" in i["detail"] for i in c.get("/api/admin/audit", params={"action": "bi.report_refreshed"}).json()["items"])


def test_changes_and_failures_at_the_source_are_reported_without_changing_the_layout(rep):
    from app.db import SessionLocal
    from app.models import Report
    c, rid, ra, rb = rep["c"], rep["id"], rep["ra"], rep["rb"]
    with SessionLocal() as db:
        r = db.get(Report, rid)
        original = dict(r.sources)
        spec_before = r.spec
        srcs = dict(r.sources)
        srcs[ra] = {**srcs[ra], "sql": srcs[ra]["sql"].replace("AS revenue", "AS turnover").replace("ORDER BY revenue", "ORDER BY turnover")}      # a column renamed at the source
        srcs[rb] = {**srcs[rb], "sql": "SELECT no_such_column FROM orders"}                     # an answer that now fails
        r.sources = srcs
        db.commit()
    try:
        out = c.post(f"/api/bi/reports/{rid}/refresh", headers=H).json()
        assert out["status"] == "partial"
        ch = out["changes"][0]
        assert ch["gone"] == ["revenue"] and ch["new"] == ["turnover"]
        assert any("revenue no longer returned" in w and "new column turnover" in w for w in out["warnings"])
        assert any("could not be run" in w for w in out["warnings"])
        assert any("No longer fits the data" in w for w in out["warnings"])                   # parts using revenue are left out
        hist = c.get(f"/api/bi/reports/{rid}/refreshes").json()[0]
        assert hist["status"] == "partial" and hist["details"]["failed"] and hist["details"]["changed"][0]["gone"] == ["revenue"]
        with SessionLocal() as db:
            assert db.get(Report, rid).spec == spec_before                                       # the saved layout is untouched
    finally:
        with SessionLocal() as db:
            db.get(Report, rid).sources = original
            db.commit()
    assert c.post(f"/api/bi/reports/{rid}/refresh", headers=H).json()["status"] == "ok"


def test_pdf_has_the_viewers_figures_period_freshness_and_caveats(rep):
    c, rid, conn, a = rep["c"], rep["id"], rep["conn"], rep["a"]
    cc = next(x for x in c.get("/api/connections").json() if x["id"] == conn)
    c.put(f"/api/connections/{conn}", headers=H, json={**cc, "currency": "GBP"})
    try:
        r = c.get(f"/api/bi/reports/{rid}/pdf")
        assert r.status_code == 200 and r.content[:4] == b"%PDF" and "Export-review.pdf" in r.headers["content-disposition"]
        text = _pdf_text(r.content)
        for want in ("Export review", "Live data, refreshed", "Period 2024-01-01", "Notes and caveats", "Page 1 of", "Key figures (computed from the data)",
                     "Generated", "AI based Business Intelligence Assistant", "the AI", "£856,702.39", "Source: “revenue by region”"):
            assert want in text, want
        v, vid = _login(c, "bi-pdf-viewer@test.local", name="Pia Viewer")
        c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": vid, "can_edit": False}]})
        f = c.post("/api/admin/filters", headers=H, json={"connection_id": conn, "table_name": "customers", "condition": "region = 'North'",
                                                           "scope": "user", "user_id": vid}).json()["id"]
        try:
            theirs = _pdf_text(v.get(f"/api/bi/reports/{rid}/pdf").content)
            north = next(row[1] for row in a["rows"] if row[0] == "North")
            assert f"£{north:,.2f}" in theirs and "£856,702.39" not in theirs and "Pia Viewer" in theirs
        finally:
            c.delete(f"/api/admin/filters/{f}", headers=H)
    finally:
        c.put(f"/api/connections/{conn}", headers=H, json={**cc, "currency": cc.get("currency") or ""})
    assert any(f"report #{rid}" in i["detail"] and "pdf" in i["detail"] for i in c.get("/api/admin/audit", params={"action": "bi.report_exported"}).json()["items"])


def test_tables_export_to_excel_and_csv(rep):
    import openpyxl
    c, rid, ra, a = rep["c"], rep["id"], rep["ra"], rep["a"]
    r = c.get(f"/api/bi/reports/{rid}/export.xlsx")
    assert r.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r.content))
    assert wb.sheetnames[0] == "About" and len(wb.sheetnames) == 3
    about = [[c.value for c in row] for row in wb["About"].iter_rows()]
    assert ["Report", "Export review"] in [r_[:2] for r_ in about] and not any("SELECT" in str(x) for row in about for x in row)
    sheet = wb[next(n for n in wb.sheetnames if n.startswith("revenue by region"))]
    assert [x.value for x in sheet[1]][:2] == ["Region", "Revenue"] and sheet.max_row == len(a["rows"]) + 1
    csv_ = c.get(f"/api/bi/reports/{rid}/export.csv", params={"result": ra})
    assert csv_.status_code == 200 and csv_.text.lstrip("﻿").startswith("Region,Revenue")
    assert c.get(f"/api/bi/reports/{rid}/export.csv", params={"result": "r999999"}).status_code == 404
    other, _ = _login(c, "bi-export-other@test.local")
    assert other.get(f"/api/bi/reports/{rid}/export.xlsx").status_code == 404                  # not shared with them
    assert other.get(f"/api/bi/reports/{rid}/pdf").status_code == 404
