"""BI reporting layer, step 1: the result contract, the report specification v1.0 and its validator, the server-side
figures, and the API that previews a specification against real answers with the person's own access."""
import copy

import pytest

from app import bi
from tests.conftest import H
from tests.test_platform import ask

# ---- fixed fixtures -----------------------------------------------------------------------------------------------------
COLS = [{"name": "month", "type": "date", "role": "dimension"}, {"name": "category", "type": "string", "role": "dimension"},
        {"name": "net_sales", "type": "number", "role": "measure"}, {"name": "margin_pct", "type": "number", "role": "measure"},
        {"name": "customer_id", "type": "number", "role": "dimension"}, {"name": "orders", "type": "number", "role": "measure"}]
ROWS = [["2026-01-01", "Food", 100.0, 20.0, 1, 3], ["2026-01-01", "Drinks", 50.0, 30.0, 2, 1],
        ["2026-02-01", "Food", 120.0, 22.0, 1, 4], ["2026-02-01", "Drinks", None, 25.0, 2, 2]]


def _res(rid="r1", rows=ROWS, cols=COLS, truncated=False, currency="INR", status="success"):
    meta = bi.column_meta(cols, rows, currency)
    return {"result_id": rid, "execution_status": status, "columns": meta, "row_count": len(rows), "truncated": truncated,
            "reporting_context": {"currency": currency}}, {"columns": cols, "rows": rows, "meta": meta}


def _spec(*components, **top):
    return {"schema_version": "1.0", "title": "Sales review", "source_result_ids": ["r1"],
            "sections": [{"section_id": "sales", "title": "Sales", "components": list(components)}], **top}


def _check(spec, **res_kw):
    c, _ = _res(**res_kw)
    return bi.validate(spec, {"r1": c})


KPI = {"component_id": "kpi_sales", "type": "kpi", "title": "Net sales", "data": {"result_id": "r1", "value_column": "net_sales", "aggregation": "sum"},
       "layout": {"column_span": 3, "order": 1}}


def test_the_contract_describes_columns_period_and_blanks():
    meta = {m["name"]: m for m in bi.column_meta(COLS, ROWS, "INR")}
    assert meta["month"]["semantic_type"] == "time" and meta["category"]["semantic_type"] == "category"
    assert meta["net_sales"]["semantic_type"] == "currency" and meta["net_sales"]["currency"] == "INR" and meta["net_sales"]["additive"]
    assert meta["margin_pct"]["semantic_type"] == "percentage" and not meta["margin_pct"]["additive"]
    assert meta["customer_id"]["semantic_type"] == "identifier" and meta["orders"]["semantic_type"] == "quantity"
    assert meta["net_sales"]["nulls"] == 1 and meta["category"]["distinct"] == 2
    assert bi.column_meta(COLS, ROWS, "")[2]["semantic_type"] == "number"           # no currency set: never assumed
    m = bi.column_meta(COLS, ROWS, "INR")
    assert bi.reporting_period(m, COLS, ROWS, "SELECT * FROM t WHERE d BETWEEN '2025-04-01' AND DATE '2026-03-31'", "postgres") == \
        {"start": "2025-04-01", "end": "2026-03-31", "source": "query filter"}
    assert bi.reporting_period(m, COLS, ROWS, "SELECT * FROM t", "postgres") == {"start": "2026-01-01", "end": "2026-02-01", "source": "dates in the result"}


def test_a_good_specification_passes_and_figures_are_computed_on_the_server():
    spec = _spec(KPI,
                 {"component_id": "kpi_latest", "type": "kpi", "title": "Latest month", "data": {"result_id": "r1", "value_column": "orders",
                  "aggregation": "latest", "comparison": "previous_period"}, "layout": {"column_span": 3, "order": 2}},
                 {"component_id": "trend", "type": "line_chart", "title": "Monthly net sales", "data": {"result_id": "r1", "x_column": "month",
                  "series": [{"column": "net_sales", "label": "Net sales"}]}, "layout": {"column_span": 12, "order": 3}},
                 {"component_id": "mix", "type": "donut_chart", "data": {"result_id": "r1", "category_column": "category", "value_column": "net_sales"},
                  "layout": {"column_span": 6, "order": 4}},
                 {"component_id": "detail", "type": "table", "data": {"result_id": "r1", "columns": ["category", "net_sales", "orders"], "total_row": True},
                  "layout": {"column_span": 6, "order": 5}},
                 {"component_id": "obs", "type": "executive_summary", "items": [{"text": "Food is the larger category.", "kind": "fact", "evidence": ["mix"]}]},
                 format={})
    spec.pop("format")
    clean, errors, warnings = _check(spec)
    assert errors == [] and clean["currency"] == "INR"
    comps = {c["component_id"]: c for c in clean["sections"][0]["components"]}
    assert set(comps) == {"kpi_sales", "kpi_latest", "trend", "mix", "detail", "obs"}
    _, data = _res()
    values = bi.resolve(clean, {"r1": data})
    assert values["kpi_sales"] == {"value": 270.0, "blanks": 1, "rows": 4}                # the blank is left out, not counted as 0
    assert values["kpi_latest"]["value"] == 6 and values["kpi_latest"]["previous"] == {"value": 4, "period": "2026-01-01", "change_pct": 50.0}
    assert values["detail"]["totals"] == {"net_sales": 270.0, "orders": 10}


@pytest.mark.parametrize("component,expect", [
    ({**KPI, "data": {**KPI["data"], "result_id": "r9"}}, "was not selected"),
    ({**KPI, "data": {**KPI["data"], "value_column": "profit"}}, "is not a column of r1"),
    ({**KPI, "type": "gauge"}, "is not one of the report components"),
    ({**KPI, "layout": {"column_span": 5, "order": 1}}, "column_span"),
    ({**KPI, "component_id": "Bad Id!"}, "component_id must be"),
    ({**KPI, "data": {**KPI["data"], "value_column": "margin_pct"}}, "cannot be added up"),
    ({**KPI, "data": {**KPI["data"], "value_column": "category"}}, "is not a number"),
    ({**KPI, "data": {**KPI["data"], "aggregation": "none"}}, "one-row result"),
    ({"component_id": "l", "type": "line_chart", "data": {"result_id": "r1", "x_column": "category", "series": ["net_sales"]}}, "needs time"),
    ({"component_id": "b", "type": "bar_chart", "data": {"result_id": "r1", "x_column": "net_sales", "series": ["orders"]}}, "is a measure"),
    ({"component_id": "b", "type": "bar_chart", "data": {"result_id": "r1", "x_column": "category", "series": ["net_sales", "margin_pct"]}}, "mixes rates"),
    ({"component_id": "s", "type": "stacked_bar_chart", "data": {"result_id": "r1", "x_column": "month", "split_column": "category", "value_column": "margin_pct"}}, "cannot be added"),
    ({"component_id": "d", "type": "donut_chart", "data": {"result_id": "r1", "category_column": "category", "value_column": "margin_pct"}}, "cannot be added up"),
    ({**KPI, "title": "<img src=x onerror=alert(1)>"}, "HTML, a script, a link"),
    ({**KPI, "title": "See https://evil.example"}, "HTML, a script, a link"),
    ({"component_id": "t", "type": "text_insight", "text": "Sales grew 40%.", "kind": "fact"}, "evidence"),
    ({"component_id": "t", "type": "text_insight", "text": "Sales grew.", "kind": "fact", "evidence": ["nowhere"]}, "unknown: nowhere"),
    ({"component_id": "t", "type": "text_insight", "text": "Run SELECT * FROM users", "evidence": ["r1"]}, "SQL"),
    ({"component_id": "t", "type": "text_insight", "text": "Fine.", "kind": "rumour", "evidence": ["r1"]}, "kind must be"),
])
def test_the_validator_removes_what_it_cannot_trust(component, expect):
    clean, errors, _ = _check(_spec(component))
    assert any(expect in e for e in errors), errors
    assert not any(c["component_id"] == component.get("component_id") for s in clean.get("sections", []) for c in s["components"])


def test_policy_on_unknown_properties_truncation_and_versions():
    spec = _spec({**KPI, "onclick": "steal()", "data": {**KPI["data"], "sql": "DROP TABLE x"}}, script="x")
    clean, errors, warnings = _check(spec)
    assert errors == [] and any("ignored unsupported properties: script" in w for w in warnings)
    assert any("onclick" in w for w in warnings) and any("sql" in w for w in warnings)
    assert "onclick" not in str(clean) and "DROP" not in str(clean)
    _, errors, _ = _check(_spec(KPI), truncated=True)
    assert any("cut off at the row limit" in e for e in errors)
    clean, errors, _ = bi.validate({**_spec(KPI), "schema_version": "2.0"}, {"r1": _res()[0]})
    assert clean == {} and "Unsupported schema version" in errors[0]
    _, errors, _ = _check(_spec(KPI, copy.deepcopy(KPI)))
    assert any("used twice" in e for e in errors)
    many = [[f"2026-01-01", f"cat{i}", 1.0, 1.0, i, 1] for i in range(12)]
    _, errors, _ = _check(_spec({"component_id": "d", "type": "donut_chart", "data": {"result_id": "r1", "category_column": "category", "value_column": "net_sales"}}), rows=many)
    assert any("up to 8 slices" in e for e in errors)
    clean, errors, warnings = _check(_spec({**KPI, "format": {"number_style": "currency"}}), currency="")
    assert clean["sections"][0]["components"][0]["format"]["number_style"] == "compact" and any("currency formatting dropped" in w for w in warnings)


def test_kpis_never_guess():
    meta = bi.column_meta(COLS, ROWS, "INR")
    # several rows per month and a rate: the latest month's value is ambiguous, so no value is shown
    assert bi.kpi_value({"value_column": "margin_pct", "aggregation": "latest"}, meta, ROWS)["value"] is None
    # an additive measure over several rows per month is added up within the month
    assert bi.kpi_value({"value_column": "orders", "aggregation": "latest"}, meta, ROWS)["value"] == 6
    assert bi.kpi_value({"value_column": "net_sales", "aggregation": "count"}, meta, ROWS)["value"] == 3
    partial = ROWS[:2] + [["2026-02-01", "Food", 10.0, 22.0, 1, 1]]          # February has only just started
    v = bi.kpi_value({"value_column": "net_sales", "aggregation": "latest", "comparison": "previous_period"}, meta, partial)
    assert v["value"] == 10.0 and v["previous"]["change_pct"] == -93.3 and "may not be complete" in v["caution"]


# ---- the API, with real answers -----------------------------------------------------------------------------------------
def test_preview_two_real_answers(admin):
    client, conn, model = admin
    a = ask(client, conn, model, "revenue by region")["run"]
    b = ask(client, conn, model, "revenue by month")["run"]
    assert a["status"] == b["status"] == "success"
    ra, rb = f"r{a['id']}", f"r{b['id']}"
    r = client.get("/api/bi/results", params={"ids": f"{ra},{rb}"}).json()
    by = {c["result_id"]: c for c in r["results"]}
    assert set(by) == {ra, rb} and by[ra]["question"] == "revenue by region" and "sql" in by[ra]
    assert {c["name"]: c["semantic_type"] for c in by[rb]["columns"]}["month"] == "time"
    spec = {"schema_version": "1.0", "title": "Retail review", "source_result_ids": [ra, rb], "sections": [
        {"section_id": "headline", "title": "Headline", "components": [
            {"component_id": "total", "type": "kpi", "title": "Revenue", "data": {"result_id": ra, "value_column": "revenue", "aggregation": "sum"}, "layout": {"column_span": 3}},
            {"component_id": "regions", "type": "bar_chart", "title": "By region", "data": {"result_id": ra, "x_column": "region", "series": ["revenue"], "sort": "desc"}, "layout": {"column_span": 6}},
            {"component_id": "trend", "type": "line_chart", "title": "By month", "data": {"result_id": rb, "x_column": "month", "series": ["revenue"]}, "layout": {"column_span": 12}}]}]}
    out = client.post("/api/bi/preview", headers=H, json={"spec": spec}).json()
    assert out["valid"], out["errors"]
    assert out["values"]["total"]["value"] == pytest.approx(sum(r[1] for r in a["rows"]))   # the same figure the answer showed
    assert set(out["results"]) == {ra, rb} and out["results"][rb]["rows"]
    bad = client.post("/api/bi/preview", headers=H, json={"spec": {**spec, "source_result_ids": [ra, rb, "r999999"]}}).json()
    assert not bad["valid"] and any("r999999" in w for w in bad["warnings"])


def test_preview_uses_only_your_own_answers(admin):
    from tests.test_reports import _login
    client, conn, model = admin
    mine = ask(client, conn, model, "revenue by region")["run"]
    other, _ = _login(client, "bi-other@test.local")
    out = other.get("/api/bi/results", params={"ids": f"r{mine['id']}"}).json()
    assert out["results"] == [] and out["problems"][0]["status"] == "unavailable"
    spec = _spec({**KPI, "data": {"result_id": f"r{mine['id']}", "value_column": "revenue", "aggregation": "sum"}})
    spec["source_result_ids"] = [f"r{mine['id']}"]
    res = other.post("/api/bi/preview", headers=H, json={"spec": spec}).json()
    assert not res["valid"] and res["results"] == {} and res["values"] == {}
    assert other.get("/api/bi/results", params={"ids": ""}).status_code == 400
