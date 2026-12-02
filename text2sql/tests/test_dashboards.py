"""Dashboards (an AI report with layout "dashboard"): pages, KPI cards with their trend, area charts, bars with a reference,
tables with in-cell bars, and filters at the top that narrow every answer of a linked data model. The rules: a filter only
ever narrows what the viewer may already see (their own data filters still apply underneath), chosen values reach the SQL
only as literals, links are checked against the data model's schema, an answer a filter cannot reach says so, and the
figures under a filter equal a separate calculation from the data files."""
import csv
import json
from collections import defaultdict
from pathlib import Path

import pytest

from tests.conftest import H
from tests.test_platform import ask
from tests.test_reports import _login

DATA = Path(__file__).parent.parent / "sample_data" / "fmcg"
QS = ["What is net sales by region?", "What is monthly net sales?", "What is net sales and gross margin by channel?"]


def _csv(name):
    with open(DATA / f"{name}.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _net_sales_by_region():
    """Net sales per region worked out from the files: issued invoice lines less credit-note lines."""
    cust = {c["customer_id"]: c for c in _csv("customers")}
    inv = {i["invoice_no"]: i for i in _csv("invoices")}
    cn = {n["credit_note_no"]: n for n in _csv("credit_notes")}
    out = defaultdict(float)
    for ln in _csv("invoice_lines"):
        i = inv[ln["invoice_no"]]
        if i["status"] == "Issued":
            out[cust[i["customer_id"]]["region"]] += float(ln["net_amount"])
    for c in _csv("credit_note_lines"):
        out[cust[cn[c["credit_note_no"]]["customer_id"]]["region"]] -= float(c["net_amount"])
    return out


@pytest.fixture(scope="module")
def dash(admin):
    client, _, model = admin
    conn = next(c for c in client.get("/api/connections").json() if c["name"] == "Sample: FMCG distribution")
    runs = {q: ask(client, conn["id"], model, q)["run"] for q in QS}
    ids = [f"r{runs[q]['id']}" for q in QS]
    draft = client.post("/api/bi/dashboard-draft", headers=H, json={"result_ids": ids, "title": "Sales dashboard"}).json()
    return {"c": client, "conn": conn, "ids": ids, "draft": draft, "model": model}


def _save(c, spec, ids):
    r = c.post("/api/bi/reports", headers=H, json={"spec": spec, "result_ids": ids})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _region_filter(dash):
    return {"filter_id": "region", "label": "Region", "kind": "values", "multi": True,
            "links": [{"source_id": dash["conn"]["id"], "table": "customers", "column": "region"}]}


def test_the_draft_has_pages_kpis_with_trends_charts_tables_and_suggested_filters(dash):
    spec = dash["draft"]["spec"]
    assert spec["layout"] == "dashboard" and [p["title"] for p in spec["pages"]] == ["Overview", "Details"]
    comps = [c for s in spec["sections"] for c in s["components"]]
    assert any(c["type"] == "kpi" and c["data"].get("sparkline") and c["format"].get("icon") for c in comps)
    assert any(c["type"] == "area_chart" for c in comps) and any(c["type"] == "bar_chart" for c in comps)
    tables = [c for c in comps if c["type"] == "table"]
    assert len(tables) == len(QS) and all(t["data"].get("bars") for t in tables)
    kinds = {f["kind"] for f in spec["filters"]}
    labels = {f["label"].lower() for f in spec["filters"]}
    assert "year" in kinds and "region" in labels, spec["filters"]
    assert all(ln["source_id"] == dash["conn"]["id"] for f in spec["filters"] for ln in f["links"])


def test_a_region_filter_narrows_every_answer_and_matches_the_files(dash):
    c = dash["c"]
    spec = {**dash["draft"]["spec"], "filters": [_region_filter(dash)]}
    rid = _save(c, spec, dash["ids"])
    full = c.get(f"/api/bi/reports/{rid}").json()
    north = c.get(f"/api/bi/reports/{rid}", params={"filters": json.dumps({"region": {"values": ["North"]}})}).json()
    assert north["selection"] == {"region": {"values": ["North"]}}
    by_region, monthly, channel = (north["results"][i] for i in dash["ids"])
    names = [col["name"] for col in by_region["columns"]]
    assert {r[names.index("region")] for r in by_region["rows"]} == {"North"}           # the filtered table itself
    want = _net_sales_by_region()["North"]
    net = next(n for n in names if "net" in n)
    assert abs(by_region["rows"][0][names.index(net)] - want) < 1.0
    m_names = [col["name"] for col in monthly["columns"]]
    m_net = next(n for n in m_names if "net" in n)
    assert abs(sum(r[m_names.index(m_net)] for r in monthly["rows"]) - want) < 1.0          # invoices narrowed through the join
    f_monthly = full["results"][dash["ids"][1]]
    assert sum(r[m_names.index(m_net)] for r in f_monthly["rows"]) > want + 1               # unfiltered is more
    assert monthly["contract"]["picked_filters"] == {"applied": ["region"], "not_applied": []}
    assert monthly["contract"]["reporting_context"]["row_filters_applied"] == 0             # not counted as an access filter


def test_chosen_values_are_only_literals_and_links_are_checked(dash):
    c = dash["c"]
    bad_links = [{"source_id": dash["conn"]["id"], "table": "customers", "column": "region"},
                 {"source_id": 999999, "table": "customers", "column": "region"},           # not a data model of this dashboard
                 {"source_id": dash["conn"]["id"], "table": "customers; drop table x", "column": "region"}]
    spec = {**dash["draft"]["spec"], "filters": [{"filter_id": "region", "label": "Region", "kind": "values", "links": bad_links},
                                                {"filter_id": "ghost", "label": "Ghost", "kind": "values",
                                                 "links": [{"source_id": dash["conn"]["id"], "table": "customers", "column": "no_such"}]}]}
    rid = _save(c, spec, dash["ids"])
    saved = c.get(f"/api/bi/reports/{rid}").json()["spec"]["filters"]
    assert saved[0]["links"] == [{"source_id": dash["conn"]["id"], "table": "customers", "column": "region"}] and saved[1]["links"] == []
    evil = c.get(f"/api/bi/reports/{rid}", params={"filters": json.dumps({"region": {"values": ["North' OR '1'='1", "x\"); DROP TABLE customers; --"]}})}).json()
    assert evil["warnings"] == [] or all("could not be run" not in w for w in evil["warnings"])
    rows = evil["results"][dash["ids"][0]]["rows"]
    assert rows == []                                                                       # no region has that name: nothing, not everything
    assert c.post("/api/connections", headers=H, json={}).status_code in (400, 422)        # the app is still fine
    assert len(c.get(f"/api/bi/reports/{rid}").json()["results"][dash["ids"][0]]["rows"]) == 4


def test_a_filter_never_widens_a_viewers_own_access(dash):
    c = dash["c"]
    spec = {**dash["draft"]["spec"], "filters": [_region_filter(dash)]}
    rid = _save(c, spec, dash["ids"])
    viewer, uid = _login(c, "dash-north@example.com")
    c.post(f"/api/admin/connections/{dash['conn']['id']}/access", headers=H, json={"user_ids": [uid]})
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": dash["conn"]["id"], "table_name": "customers",
                                                       "condition": "region = 'North'", "scope": "user", "user_id": uid}).json()
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": uid, "can_edit": False}]})
    try:
        south = viewer.get(f"/api/bi/reports/{rid}", params={"filters": json.dumps({"region": {"values": ["South"]}})}).json()
        assert south["results"][dash["ids"][0]]["rows"] == []                                # North only AND South = nothing
        vals = viewer.post("/api/bi/filter-values", headers=H, json={"kind": "values", "links": spec["filters"][0]["links"]}).json()
        assert vals["values"] == ["North"]                                                   # the list shows only what they may see
        allv = c.post("/api/bi/filter-values", headers=H, json={"kind": "values", "links": spec["filters"][0]["links"]}).json()
        assert set(allv["values"]) >= {"North", "South", "East", "West"}
    finally:
        c.delete(f"/api/admin/filters/{f['id']}", headers=H)
        c.delete(f"/api/admin/users/{uid}", headers=H)


def test_year_and_date_range_filters_and_unlinked_answers_say_so(dash):
    c = dash["c"]
    cid = dash["conn"]["id"]
    years = c.post("/api/bi/filter-values", headers=H, json={"kind": "year", "links": [{"source_id": cid, "table": "invoices", "column": "invoice_date"}]}).json()
    assert years["values"] == [2025, 2026], years
    spec = {**dash["draft"]["spec"], "filters": [
        {"filter_id": "year", "label": "Year", "kind": "year", "links": [{"source_id": cid, "table": "invoices", "column": "invoice_date"},
                                                                          {"source_id": cid, "table": "credit_notes", "column": "credit_note_date"}]},
        {"filter_id": "period", "label": "Period", "kind": "date_range", "links": [{"source_id": cid, "table": "invoices", "column": "invoice_date"},
                                                                                   {"source_id": cid, "table": "credit_notes", "column": "credit_note_date"}]},
        {"filter_id": "unlinked", "label": "Elsewhere", "kind": "values", "links": []}]}
    rid = _save(c, spec, dash["ids"])
    y = c.get(f"/api/bi/reports/{rid}", params={"filters": json.dumps({"year": {"years": [2025]}, "unlinked": {"values": ["x"]}})}).json()
    monthly = y["results"][dash["ids"][1]]
    t = next(i for i, col in enumerate(monthly["columns"]) if col["name"] == "month")
    assert monthly["rows"] and all(str(r[t]).startswith("2025") for r in monthly["rows"])
    assert monthly["contract"]["picked_filters"] == {"applied": ["year"], "not_applied": ["unlinked"]}
    q = c.get(f"/api/bi/reports/{rid}", params={"filters": json.dumps({"period": {"from": "2026-01-01", "to": "2026-03-31"}})}).json()
    months = sorted(str(r[t])[:7] for r in q["results"][dash["ids"][1]]["rows"])
    assert months == ["2026-01", "2026-02", "2026-03"], months


def test_defaults_are_used_when_nothing_is_chosen_and_by_scheduled_pdfs(dash):
    c = dash["c"]
    spec = {**dash["draft"]["spec"], "filters": [{**_region_filter(dash), "default": {"values": ["East"]}}]}
    rid = _save(c, spec, dash["ids"])
    out = c.get(f"/api/bi/reports/{rid}").json()
    assert out["selection"] == {"region": {"values": ["East"]}}
    rows = out["results"][dash["ids"][0]]["rows"]
    assert {r[0] for r in rows} == {"East"}
    cleared = c.get(f"/api/bi/reports/{rid}", params={"filters": json.dumps({})}).json()      # "Clear all": every region
    assert len(cleared["results"][dash["ids"][0]]["rows"]) == 4
    pdf = c.get(f"/api/bi/reports/{rid}/pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    from tests.test_bi_pilot import _pdf_text
    text = _pdf_text(pdf.content)
    assert "Filters: Region: East" in text and "Overview" in text and "Details" in text        # pages and filters printed
    north = _pdf_text(c.get(f"/api/bi/reports/{rid}/pdf", params={"filters": json.dumps({"region": {"values": ["North"]}})}).content)
    assert "Filters: Region: North" in north
    assert c.get(f"/api/bi/reports/{rid}/pptx").status_code == 200
    assert c.get(f"/api/bi/reports/{rid}/export.xlsx").status_code == 200


def test_new_parts_are_checked(dash):
    from app import bi
    k = next(iter(dash["draft"]["spec"]["sections"]))
    contracts = {}
    c = dash["c"]
    res = c.get("/api/bi/results", params={"ids": ",".join(dash["ids"])}).json()
    contracts = {k["result_id"]: k for k in res["results"]}
    rid = dash["ids"][2]
    cols = [m["name"] for m in contracts[rid]["columns"]]
    net = next(n for n in cols if "net" in n)
    pct = next((n for n in cols if "pct" in n or "percent" in n or "margin" in n and n != net), None)
    spec = {"schema_version": "1.0", "title": "T", "layout": "dashboard", "pages": [{"page_id": "a", "title": "A"}, {"page_id": "a", "title": "B"}],
            "sections": [{"section_id": "s", "page": "nope", "components": [
                {"component_id": "b1", "type": "bar_chart", "data": {"result_id": rid, "x_column": "channel", "series": [{"column": net}],
                                                                     "reference_column": net, "reference_label": "Target"}},
                {"component_id": "b2", "type": "bar_chart", "data": {"result_id": rid, "x_column": "channel", "series": [{"column": net}],
                                                                     "reference_column": pct}},
                {"component_id": "t1", "type": "table", "data": {"result_id": rid, "bars": [net, "channel"]}},
                {"component_id": "k1", "type": "kpi", "format": {"icon": "rocket"}, "data": {"result_id": rid, "value_column": net, "aggregation": "sum", "sparkline": True}}]}]}
    clean, errors, warnings = bi.validate(spec, contracts)
    assert [p["page_id"] for p in clean["pages"]] == ["a", "page_2"] and clean["sections"][0]["page"] == "a"
    ids = {c["component_id"]: c for c in clean["sections"][0]["components"]}
    assert ids["b1"]["data"]["reference_label"] == "Target"
    assert ("b2" not in ids) == bool(pct)                                                  # a rate against amounts is refused
    assert ids["t1"]["data"]["bars"] == [net]                                              # only number columns get bars
    assert "sparkline" not in ids["k1"]["data"] and "icon" not in ids["k1"]["format"]      # no time column; unknown icon


# ---- a dashboard from a description ------------------------------------------------------------------------------------
def _requests():
    import urllib.request
    from tests.conftest import FAKE_PORT
    return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{FAKE_PORT}/requests").read())


def test_a_described_dashboard_is_proposed_from_training_without_data(dash):
    c = dash["c"]
    cid = dash["conn"]["id"]
    out = c.post("/api/bi/dashboard-plan", headers=H, json={"goal": "Product analysis and sales by channel", "connection_ids": [cid]}).json()
    assert len(out["items"]) >= 4 and all(it["connection_id"] == cid and it["verified"] for it in out["items"]), out
    assert all(it["visual"] in ("kpi", "trend", "bar", "donut", "table") for it in out["items"])
    prompt = next(r for r in reversed(_requests()) if "You plan business dashboards" in json.dumps(r))
    text = json.dumps(prompt)
    assert "Verified questions" in text and "invoice_lines" in text                      # names and training ...
    customers = [r["customer_name"] for r in _csv("customers")]
    assert not any(name in text for name in customers)                                   # ... never data


def test_building_answers_the_reviewed_questions_and_marks_new_ones(dash, admin):
    c = dash["c"]
    retail = next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: Retail sales")["id"]
    plan = c.post("/api/bi/dashboard-plan", headers=H, json={"goal": "Revenue and products", "connection_ids": [retail]}).json()
    new = [it for it in plan["items"] if not it["verified"]]
    assert [it["question"] for it in new] == ["What is revenue by region?"]
    items = [{**it, "visual": "donut" if it["verified"] else it["visual"]} for it in plan["items"]]
    built = c.post("/api/bi/dashboard-build", headers=H, json={"items": items, "title": "Retail review"}).json()
    assert built["spec"]["layout"] == "dashboard" and built["spec"]["title"] == "Retail review" and not built["problems"], built
    rid = _save(c, built["spec"], built["result_ids"])
    out = c.get(f"/api/bi/reports/{rid}").json()
    flags = {v["contract"]["question"]: v["contract"].get("verified") for v in out["results"].values()}
    assert flags["What is revenue by region?"] is False and sum(1 for v in flags.values() if v) == len(flags) - 1
    chats = [x["title"] for x in c.get("/api/chat/conversations").json()]
    assert "Dashboard: Retail review" in chats                                           # the answers are the person's own


def test_planning_falls_back_to_verified_questions_and_checks_access(dash):
    c = dash["c"]
    cid = dash["conn"]["id"]
    out = c.post("/api/bi/dashboard-plan", headers=H, json={"goal": "unplannable products", "connection_ids": [cid]}).json()
    assert out["problem"] and len(out["items"]) >= 4 and all(it["verified"] for it in out["items"])
    combined = next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: SAP + CRM")["id"]
    assert c.post("/api/bi/dashboard-plan", headers=H, json={"goal": "Customers", "connection_ids": [combined]}).status_code == 400
    assert c.post("/api/bi/dashboard-plan", headers=H, json={"goal": "Customers", "connection_ids": [999999]}).status_code == 404
    viewer, uid = _login(c, "dash-noaccess@example.com")
    cc = next(x for x in c.get("/api/connections").json() if x["id"] == cid)
    c.put(f"/api/connections/{cid}", headers=H, json={**cc, "restricted": True})               # this person may not use it
    try:
        assert viewer.post("/api/bi/dashboard-plan", headers=H, json={"goal": "Sales", "connection_ids": [cid]}).status_code == 404
        assert viewer.post("/api/bi/dashboard-build", headers=H, json={"items": [{"question": "What is net sales by region?", "connection_id": cid}]}).status_code == 404
    finally:
        c.put(f"/api/connections/{cid}", headers=H, json={**cc, "restricted": False})
        c.delete(f"/api/admin/users/{uid}", headers=H)


def test_kpi_cards_may_take_a_sixth_charts_may_not_and_the_draft_puts_kpis_in_one_row(dash):
    from app import bi
    c = dash["c"]
    res = c.get("/api/bi/results", params={"ids": ",".join(dash["ids"])}).json()
    contracts = {k["result_id"]: k for k in res["results"]}
    rid = dash["ids"][2]
    net = next(m["name"] for m in contracts[rid]["columns"] if "net" in m["name"])
    spec = {"schema_version": "1.0", "title": "T", "layout": "dashboard", "pages": [{"page_id": "a", "title": "A"}],
            "sections": [{"section_id": "s", "page": "a", "components": [
                {"component_id": "k1", "type": "kpi", "data": {"result_id": rid, "value_column": net, "aggregation": "sum"}, "layout": {"column_span": 2, "order": 0}},
                {"component_id": "b1", "type": "bar_chart", "data": {"result_id": rid, "x_column": "channel", "series": [{"column": net}]},
                 "layout": {"column_span": 2, "order": 1}}]}]}
    clean, errors, _ = bi.validate(spec, contracts)
    ids = {x["component_id"]: x for x in clean["sections"][0]["components"]}
    assert ids["k1"]["layout"]["column_span"] == 2 and "b1" not in ids and any("b1" in e for e in errors)
    kpis = [x for s in dash["draft"]["spec"]["sections"] for x in s["components"] if x["type"] == "kpi"]
    assert kpis and sum(x["layout"]["column_span"] for x in kpis) <= 12          # one row


def _click(rid, column, value):
    return {"filters": json.dumps({"click": {"result_id": rid, "column": column, "values": [value]}})}


def test_a_click_filters_every_answer_like_the_filter_would_and_is_never_saved(dash):
    c = dash["c"]
    spec = {**dash["draft"]["spec"], "filters": []}                       # no filter on region: the click makes one
    rid = _save(c, spec, dash["ids"])
    clicked = c.get(f"/api/bi/reports/{rid}", params=_click(dash["ids"][0], "region", "North")).json()
    assert clicked["click"]["applied"] and clicked["click"]["values"] == ["North"] and clicked["click"]["label"] == "Region"
    by_region, monthly, _ = (clicked["results"][i] for i in dash["ids"])
    names = [col["name"] for col in by_region["columns"]]
    assert {r[names.index("region")] for r in by_region["rows"]} == {"North"}
    m_names = [col["name"] for col in monthly["columns"]]
    m_net = next(n for n in m_names if "net" in n)
    assert abs(sum(r[m_names.index(m_net)] for r in monthly["rows"]) - _net_sales_by_region()["North"]) < 1.0   # through the join
    assert monthly["contract"]["picked_filters"]["applied"] == ["click"]
    assert clicked["selection"] == {}                                     # the click is reported apart from the saved filters
    pdf = c.get(f"/api/bi/reports/{rid}/pdf", params=_click(dash["ids"][0], "region", "North"))
    assert pdf.status_code == 200
    from pypdf import PdfReader
    import io
    assert "Region: North" in PdfReader(io.BytesIO(pdf.content)).pages[0].extract_text()
    # a hostile value is only ever a literal; a computed column cannot filter the others
    odd = c.get(f"/api/bi/reports/{rid}", params=_click(dash["ids"][0], "region", "x' OR '1'='1")).json()
    assert odd["results"][dash["ids"][0]]["rows"] == []
    net = next(n for n in names if "net" in n)
    calc = c.get(f"/api/bi/reports/{rid}", params=_click(dash["ids"][0], net, 1)).json()
    assert calc["click"]["applied"] is False and calc["results"][dash["ids"][1]]["rows"]
    bad = c.get(f"/api/bi/reports/{rid}", params=_click(dash["ids"][0], "region; DROP TABLE x", "North")).json()
    assert bad["click"]["applied"] is False
    # saving what the viewer sees never keeps the click
    seen = {**clicked["spec"]}
    c.put(f"/api/bi/reports/{rid}", headers=H, json={"spec": seen, "result_ids": []})
    assert all(f["filter_id"] != "click" for f in c.get(f"/api/bi/reports/{rid}").json()["spec"].get("filters") or [])


def test_a_click_never_widens_a_viewers_own_access(dash):
    c = dash["c"]
    rid = _save(c, {**dash["draft"]["spec"], "filters": []}, dash["ids"])
    viewer, uid = _login(c, "dash-click-north@example.com")
    c.post(f"/api/admin/connections/{dash['conn']['id']}/access", headers=H, json={"user_ids": [uid]})
    f = c.post("/api/admin/filters", headers=H, json={"connection_id": dash["conn"]["id"], "table_name": "customers",
                                                       "condition": "region = 'North'", "scope": "user", "user_id": uid}).json()
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": uid, "can_edit": False}]})
    try:
        south = viewer.get(f"/api/bi/reports/{rid}", params=_click(dash["ids"][0], "region", "South")).json()
        assert south["click"]["applied"] and all(south["results"][i]["rows"] == [] for i in dash["ids"][:2])
    finally:
        c.delete(f"/api/admin/filters/{f['id']}", headers=H)
        c.delete(f"/api/admin/users/{uid}", headers=H)


# ---- country map card -----------------------------------------------------------------------------------------------------
def test_the_map_places_codes_names_and_aliases_adds_amounts_and_averages_rates():
    from app import bi_map
    assert bi_map.country_of("DE")["name"] == bi_map.country_of("deu")["name"] == bi_map.country_of(" Germany ")["name"]
    assert bi_map.country_of("USA")["a2"] == "US" and bi_map.country_of("UK")["a2"] == "GB" and bi_map.country_of("Mars") is None
    meta = [{"name": "c"}, {"name": "v", "additive": True}]
    rows = [["DE", 1], ["DEU", 2], ["US", 5], ["Mars", 1], [None, 3], ["FR", None]]
    v = bi_map.values({"country_column": "c", "value_column": "v"}, meta, rows)
    assert v["countries"] == {"Germany": 3, "United States of America": 5} and v["unmatched"] == ["Mars"]
    assert (v["min"], v["max"], v["raw"]["Germany"]) == (3, 5, "DE")
    rate = bi_map.values({"country_column": "c", "value_column": "v"}, [{"name": "c"}, {"name": "v", "additive": False}], [["DE", 10], ["DE", 20]])
    assert rate["countries"] == {"Germany": 15}                                   # a rate is averaged, never added up
    assert [bi_map.shade(x, 0, 100) for x in (0, 19, 20, 99, 100)] == [0, 0, 1, 4, 4]
    assert bi_map.png(v)[:4] == b"\x89PNG"
    # no outline crosses the whole map (rings over the date line are unwrapped and repeated)
    for c in bi_map.world()["countries"]:
        for r in c["rings"]:
            assert all(abs(a[0] - b[0]) < 180 for a, b in zip(r, r[1:])), c["name"]


def _sample_dash(c, title):
    rep = next(r for r in c.get("/api/reports").json() if r["title"] == title)
    return rep["id"], c.get(f"/api/bi/reports/{rep['id']}").json()


def test_a_map_card_is_checked_and_resolved_on_the_server(admin):
    c = admin[0]
    rid, d = _sample_dash(c, "SAP sales and finance dashboard")
    m = next(x for s in d["spec"]["sections"] for x in s["components"] if x["type"] == "map_chart")
    v = d["values"][m["component_id"]]
    assert v["countries"]["Germany"] == 62 and v["countries"]["United States of America"] == 46 and not v["unmatched"]
    from app import bi
    rid_m = m["data"]["result_id"]
    contracts = {rid_m: d["results"][rid_m]["contract"]}
    bad = {**d["spec"], "sections": [{"section_id": "s", "title": "", "page": "overview", "components": [
        {**m, "data": {**m["data"], "country_column": "customers", "value_column": "country"}}]}]}
    out, errors, _ = bi.validate(bad, contracts)
    assert any("not a list of countries" in e or "not a figure" in e for e in errors)
    for kind in ("pdf", "pptx"):
        assert c.get(f"/api/bi/reports/{rid}/{kind}").status_code == 200


def test_a_click_on_a_renamed_column_filters_its_table_column(admin):
    """SAP: the map's country is c.LAND1 AS country - a click on GB filters kna1.LAND1, so the customer lists narrow too."""
    c = admin[0]
    rid, d = _sample_dash(c, "SAP sales and finance dashboard")
    m = next(x for s in d["spec"]["sections"] for x in s["components"] if x["type"] == "map_chart")
    gb = c.get(f"/api/bi/reports/{rid}", params=_click(m["data"]["result_id"], "country", "GB")).json()
    assert gb["click"]["applied"] and gb["values"][m["component_id"]]["countries"] == {"United Kingdom": 27}
    overdue = next(r for r in gb["results"].values() if "overdue" in r["contract"]["question"])
    assert overdue["rows"] and overdue["contract"]["picked_filters"]["applied"] == ["click"]


# ---- sample dashboards ----------------------------------------------------------------------------------------------------
SAMPLE_DASHBOARDS = ["Retail sales dashboard", "SAP sales and finance dashboard", "FMCG distribution dashboard", "Customer service dashboard",
                     "Manufacturing dashboard", "Insurance dashboard", "Logistics dashboard", "SaaS dashboard", "Hospital dashboard"]


def test_every_sample_has_a_ready_made_dashboard_of_verified_answers(admin):
    c = admin[0]
    reps = {r["title"]: r for r in c.get("/api/reports").json()}
    for title in SAMPLE_DASHBOARDS:
        assert reps[title]["layout"] == "dashboard", title
        d = c.get(f"/api/bi/reports/{reps[title]['id']}").json()
        assert not d.get("problems"), title
        assert all(r["contract"].get("verified") is not False for r in d["results"].values()), title   # no "not yet verified"
        kinds = {x["type"] for s in d["spec"]["sections"] for x in s["components"]}
        assert "kpi" in kinds and "table" in kinds, title
        assert d["spec"].get("filters"), title


def test_sample_dashboards_are_made_once_and_a_deleted_one_does_not_come_back(admin):
    from app import main
    c = admin[0]
    from app.db import SessionLocal
    from app.models import Company
    from sqlalchemy import select
    with SessionLocal() as db:
        company = db.scalar(select(Company.id).order_by(Company.id).limit(1))
    before = len(c.get("/api/reports").json())
    main.add_sample_dashboards(company)
    assert len(c.get("/api/reports").json()) == before
    rid = next(r["id"] for r in c.get("/api/reports").json() if r["title"] == "Logistics dashboard")
    assert c.delete(f"/api/reports/{rid}", headers=H).status_code == 200
    main.add_sample_dashboards(company)
    assert "Logistics dashboard" not in {r["title"] for r in c.get("/api/reports").json()}
