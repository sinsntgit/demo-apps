"""Graph (Neo4j) answers in AI Powered BI Assistant reports and dashboards: the graph_chart component, readable node cells,
the executive / dashboard layouts, the server-drawn picture in PDF and PowerPoint. Pure Python: needs no Neo4j server
(the live path - re-running Cypher for the viewer - is in test_neo4j_live.py)."""
import io
import json
import subprocess

from app import bi, bi_layout, bi_pdf, graph_draw, graphtext

GRAPH = {"nodes": [{"id": "a", "labels": ["Person"], "props": {"name": "Ann", "secret": "x"}},
                   {"id": "b", "labels": ["Person"], "props": {"name": "Bob"}},
                   {"id": "c", "labels": ["Company"], "props": {"name": "Acme"}}],
         "rels": [{"id": "1", "type": "WORKS_AT", "start": "a", "end": "c", "props": {"since": 2012}},
                  {"id": "2", "type": "WORKS_AT", "start": "b", "end": "c", "props": {}}], "truncated": False}


def _node(n):
    return json.dumps({"id": n["id"], "labels": n["labels"], "props": n["props"]})


def _rel(r):
    return json.dumps({"id": r["id"], "type": r["type"], "start": r["start"], "end": r["end"], "props": r["props"]})


COLUMNS = [{"name": "p", "type": "text"}, {"name": "r", "type": "text"}, {"name": "c", "type": "text"}]
ROWS = [[_node(GRAPH["nodes"][0]), _rel(GRAPH["rels"][0]), _node(GRAPH["nodes"][2])],
        [_node(GRAPH["nodes"][1]), _rel(GRAPH["rels"][1]), _node(GRAPH["nodes"][2])]]


def _contract(rid="r1", graph=True):
    meta = bi.column_meta(COLUMNS, ROWS, "")
    for m in meta:
        m.update(semantic_type="graph", additive=False, data_type="string")
    k = {"query_id": "q1", "result_id": rid, "run_id": 1, "question": "Who works where?", "execution_status": "success",
         "executed_at": "2026-01-01T00:00:00Z", "data_source": {"source_id": 1, "source_name": "Company graph", "combined": False, "illustrative": False},
         "reporting_context": {"start": None, "end": None, "currency": None, "row_filters_applied": 0},
         "columns": meta, "row_count": 2, "truncated": False, "limit": None, "business_definitions": []}
    if graph:
        k["graph"] = bi.graph_summary(GRAPH)
    return k


def _spec(*comps):
    return {"schema_version": "1.0", "title": "Graph report", "source_result_ids": ["r1"],
            "sections": [{"section_id": "s1", "title": "Graph", "components": list(comps)}]}


def test_readable_cells():
    assert graphtext.cell(ROWS[0][0]) == "(Person) Ann"
    assert graphtext.cell(ROWS[0][1]) == "[WORKS_AT] since: 2012"
    assert graphtext.text("plain") == "plain" and graphtext.text(5) == 5


def test_contract_summary_has_names_and_counts_only():
    g = bi.graph_summary(GRAPH)
    assert g == {"nodes": 3, "relationships": 2, "truncated": False, "node_types": ["Company", "Person"], "relationship_types": ["WORKS_AT"]}
    assert "secret" not in json.dumps(g) and "Ann" not in json.dumps(g)
    assert bi.graph_summary({"nodes": []}) is None


def test_a_graph_component_needs_a_graph_answer():
    comp = {"component_id": "g1", "type": "graph_chart", "title": "Who works where", "data": {"result_id": "r1", "layout": "rings"}}
    spec, errors, _ = bi.validate(_spec(comp), {"r1": _contract()})
    assert not errors and spec["sections"][0]["components"][0]["data"] == {"result_id": "r1", "layout": "rings"}
    _, errors, _ = bi.validate(_spec(comp), {"r1": _contract(graph=False)})
    assert any("returned nodes" in e for e in errors)
    comp["data"]["layout"] = "spiral"                       # an unknown layout falls back to force
    spec, _, _ = bi.validate(_spec(comp), {"r1": _contract()})
    assert spec["sections"][0]["components"][0]["data"]["layout"] == "force"


def test_node_columns_cannot_be_charted_or_totalled():
    bad = {"component_id": "b1", "type": "bar_chart", "title": "x", "data": {"result_id": "r1", "x_column": "p", "series": [{"column": "r"}]}}
    kpi = {"component_id": "k1", "type": "kpi", "title": "x", "data": {"result_id": "r1", "value_column": "p", "aggregation": "sum"}}
    tab = {"component_id": "t1", "type": "table", "title": "x", "data": {"result_id": "r1", "columns": ["p", "r", "c"], "total_row": True}}
    spec, errors, _ = bi.validate(_spec(bad, kpi, tab), {"r1": _contract()})
    assert [c["component_id"] for c in spec["sections"][0]["components"]] == ["t1"] and len(errors) == 2
    assert "total_row" not in spec["sections"][0]["components"][0]["data"]


def test_resolve_carries_the_graph_for_drawing():
    comp = {"component_id": "g1", "type": "graph_chart", "title": "x", "data": {"result_id": "r1"}}
    spec, _, _ = bi.validate(_spec(comp), {"r1": _contract()})
    vals = bi.resolve(spec, {"r1": {"columns": COLUMNS, "rows": ROWS, "meta": _contract()["columns"], "graph": GRAPH}})
    assert vals["g1"]["graph"]["nodes"][0]["props"]["name"] == "Ann"


def test_executive_layout_and_dashboard_use_the_graph():
    k = {"r1": _contract()}
    spec = {"schema_version": "1.0", "title": "T", "source_result_ids": ["r1"], "sections": []}
    ex, errors, _ = bi.validate(bi_layout.executive(spec, k), k)
    types = [c["type"] for s in ex["sections"] for c in s["components"]]
    assert "graph_chart" in types and "table" in types, (errors, types)
    dash, errors, _ = bi.validate(bi_layout.dashboard(k, "D"), k)
    assert not errors and "graph_chart" in [c["type"] for s in dash["sections"] for c in s["components"]]


def test_the_ai_is_told_names_and_counts_only():
    from app import bi_ai
    view = bi_ai.model_view(_contract(), {"rows": ROWS, "columns": COLUMNS}, False)
    text = json.dumps(view)
    assert view["graph"]["node_types"] == ["Company", "Person"] and "Ann" not in text and "secret" not in text and "since" not in text


def test_every_layout_draws_a_picture():
    for lay in graph_draw.LAYOUTS:
        data = graph_draw.png(GRAPH, lay)
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and graph_draw.size(data)[0] > 500
    assert graph_draw.png({"nodes": [], "rels": []})[:4] == b"\x89PNG"


def _payload(spec, k):
    vals = bi.resolve(spec, {"r1": {"columns": COLUMNS, "rows": ROWS, "meta": k["columns"], "graph": GRAPH}})
    return {"spec": spec, "values": vals, "results": {"r1": {"contract": k, "columns": COLUMNS, "rows": ROWS}}, "warnings": [],
            "refreshed_at": "2026-01-01T00:00:00"}


def test_the_pdf_shows_the_graph_and_readable_table_cells(tmp_path):
    k = {"r1": _contract()}
    comps = [{"component_id": "g1", "type": "graph_chart", "title": "Who works where", "layout": {"column_span": 12, "order": 0}, "data": {"result_id": "r1"}},
             {"component_id": "t1", "type": "table", "title": "The rows", "layout": {"column_span": 12, "order": 1}, "data": {"result_id": "r1", "columns": ["p", "r", "c"]}}]
    spec, errors, _ = bi.validate(_spec(*comps), k)
    assert not errors
    pdf = bi_pdf.build(_payload(spec, k["r1"] and _contract()), "Tester")
    f = tmp_path / "g.pdf"
    f.write_bytes(pdf)
    text = subprocess.run(["pdftotext", "-layout", str(f), "-"], capture_output=True, text=True).stdout
    assert "(Person) Ann" in text and "[WORKS_AT] since: 2012" in text and '"props"' not in text
    imgs = subprocess.run(["pdfimages", "-list", str(f)], capture_output=True, text=True).stdout.strip().splitlines()
    assert len(imgs) >= 3                                    # header lines + the graph picture


def test_the_deck_has_a_graph_slide():
    from app import bi_pptx
    assert hasattr(bi_pptx, "graph_draw")
