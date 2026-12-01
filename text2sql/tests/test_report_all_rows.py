"""Owner-reported: report tables showed 10 rows on screen and in the PDF while the Excel export had every row, and a
'yoy_change' amount was shown as a percentage. Tables now show every row (new and saved executive reports), and a
year-over-year amount stays an amount."""
from app import bi, bi_layout


def test_executive_tables_show_every_row():
    k = {"question": "P&L by account", "columns": [
        {"name": "gl_account", "semantic_type": "identifier"}, {"name": "account_name", "semantic_type": "category", "distinct": 11},
        {"name": "amount", "semantic_type": "currency", "additive": True}]}
    spec = bi_layout.executive({"title": "T", "sections": [], "source_result_ids": ["r1"]}, {"r1": k})
    tables = [c for s in spec["sections"] for c in s["components"] if c["type"] == "table"]
    assert tables and all(c["data"]["max_rows"] == bi.MAX_TABLE_ROWS for c in tables)
    assert not any("short lists" in (s.get("description") or "") for s in spec["sections"])


def test_a_year_over_year_amount_is_not_a_percentage():
    cols = [{"name": "account", "type": "string"}, {"name": "yoy_change", "type": "number"}, {"name": "yoy_growth", "type": "number"},
            {"name": "change_pct", "type": "number"}]
    meta = {m["name"]: m["semantic_type"] for m in bi.column_meta(cols, [["a", 912506.68, 18.3, 18.3], ["b", -547818.35, -15.5, -15.5]], "EUR")}
    assert meta["yoy_change"] != "percentage" and meta["yoy_growth"] == "percentage" and meta["change_pct"] == "percentage"


def test_saved_executive_reports_switch_to_every_row_once(client):  # noqa: ARG001 - the app must exist
    from sqlalchemy import delete
    from app.db import SessionLocal
    from app.main import show_all_table_rows
    from app.models import Report, Setting
    spec = {"layout": "executive", "title": "Old", "sections": [
        {"section_id": "x_profitability", "description": "Rankings are short lists; the full lists are in the appendix.", "components": [
            {"component_id": "x_table_1", "type": "table", "data": {"result_id": "r1", "max_rows": 10}},
            {"component_id": "u_table_2", "type": "table", "data": {"result_id": "r1", "max_rows": 10}},       # a person's own: kept
            {"component_id": "x_table_3", "type": "table", "data": {"result_id": "r1", "max_rows": 7}}]},      # a person's choice: kept
        {"section_id": "x_appendix", "components": [{"component_id": "x_detail_1", "type": "table", "data": {"result_id": "r1", "max_rows": 50}}]}]}
    with SessionLocal() as db:
        db.execute(delete(Setting).where(Setting.key == "upgrade:bi_tables_all_rows"))
        r = Report(company_id=1, owner_id=1, kind="bi", title="Old", spec=spec, sources={})
        db.add(r)
        db.commit()
        rid = r.id
    show_all_table_rows()
    show_all_table_rows()                                                         # once only
    with SessionLocal() as db:
        r = db.get(Report, rid)
        rows = {c["component_id"]: c["data"]["max_rows"] for s in r.spec["sections"] for c in s["components"]}
        assert rows == {"x_table_1": bi.MAX_TABLE_ROWS, "u_table_2": 10, "x_table_3": 7, "x_detail_1": bi.MAX_TABLE_ROWS}
        assert "short lists" not in r.spec["sections"][0]["description"]
        db.delete(r)
        db.commit()
