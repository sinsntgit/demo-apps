"""Metadata graph (phase 1): joins from foreign keys and verified SQL, suggestions a steward decides on, join paths in the
prompt - and nothing changes for a data model whose graph has nothing confirmed."""
import pytest

from tests.conftest import H


def _sign_in(email, password, new="Graph-Passw0rd-1"):
    from fastapi.testclient import TestClient
    from app import security
    from app.main import app
    security.limiter._hits.pop("login:testclient", None)
    c = TestClient(app)
    assert c.post("/api/auth/login", headers=H, json={"email": email, "password": password}).status_code == 200
    c.post("/api/auth/change-password", headers=H, json={"current": password, "new": new})
    return c


def _conn(name):
    """The first company's copy of a bundled sample (other tests add companies with their own copies)."""
    from app.db import SessionLocal
    from app.models import Connection
    with SessionLocal() as db:
        return db.query(Connection).filter(Connection.name == name).order_by(Connection.id).first().id


def _prompt(conn_id, question):
    from app import engine
    from app.db import SessionLocal
    from app.models import Connection
    with SessionLocal() as db:
        c = db.get(Connection, conn_id)
        return engine.build_prompt(db, c, question, [], 1000)


def _find(edges, left, lcols, right, rcols):
    for e in edges:
        if (e["left_table"], e["left_columns"], e["right_table"], e["right_columns"]) == (left, lcols, right, rcols) or \
           (e["right_table"], e["right_columns"], e["left_table"], e["left_columns"]) == (left, lcols, right, rcols):
            return e
    return None


def test_foreign_keys_become_confirmed_joins():
    from app import graph
    tables = {"orders": {"schema": None, "name": "orders", "columns": [{"name": "id", "pk": True}, {"name": "customer_id"}],
                         "fks": [{"columns": ["customer_id"], "ref_table": "customers", "ref_columns": ["id"]}]},
              "customers": {"schema": None, "name": "customers", "columns": [{"name": "id", "pk": True}], "fks": []}}
    [e] = graph.fk_edges(tables)
    assert (e["left_table"], e["left_columns"], e["right_table"], e["right_columns"]) == ("orders", ["customer_id"], "customers", ["id"])
    assert e["origin"] == "schema" and e["cardinality"] == "N:1"
    # joins inside a CTE body count; joins to a CTE, literal conditions and unknown tables do not
    sql = ("WITH x AS (SELECT o.customer_id FROM orders o JOIN customers c ON c.id = o.customer_id AND c.id > 3) "
           "SELECT * FROM x JOIN customers k ON k.id = x.customer_id JOIN nowhere n ON n.a = k.id")
    found = [(graph.connectors.table_fqn(a), b, graph.connectors.table_fqn(c), d) for a, b, c, d in graph.sql_joins(sql, "postgres", tables)]
    assert found == [("customers", ["id"], "orders", ["customer_id"])]


def test_verified_sql_and_suggestions_on_the_sap_sample(admin):
    client = admin[0]
    sap = _conn("Sample: SAP Sales & Finance")
    g = client.get(f"/api/graph/{sap}").json()
    edges = g["edges"]
    confirmed = [e for e in edges if e["status"] == "confirmed"]
    assert len(confirmed) >= 15 and all(e["origin"] == "verified_sql" for e in confirmed)
    assert _find(confirmed, "vbrk", ["VBELN"], "vbrp", ["VBELN"])
    assert _find(confirmed, "kna1", ["KUNNR"], "vbrk", ["KUNRG"])
    composite = _find(confirmed, "bkpf", ["GJAHR", "BUKRS", "BELNR"], "bseg", ["GJAHR", "BUKRS", "BELNR"])
    assert composite and "Verified example" in composite["evidence"][0]
    sugg = [e for e in edges if e["status"] == "suggested"]
    assert _find(sugg, "vbap", ["MATNR"], "mara", ["MATNR"]) and all(e["origin"] == "names" for e in sugg)
    assert not any("SPRAS" in e["left_columns"] for e in sugg)                 # a language field is not a join key
    assert g["counts"]["confirmed"] == len(confirmed)

    from app import graph
    from app.db import SessionLocal
    from app.models import Connection
    with SessionLocal() as db:
        path = graph.shortest_path(graph.confirmed_edges(db, db.get(Connection, sap)), "vbrp", "kna1")
        assert [sorted([e.left_table, e.right_table]) for e in path] == [["vbrk", "vbrp"], ["kna1", "vbrk"]]


def test_join_paths_and_entities_reach_the_prompt(admin):
    client = admin[0]
    sap = _conn("Sample: SAP Sales & Finance")
    client.get(f"/api/graph/{sap}")
    system, _, ctx = _prompt(sap, "Net sales and gross margin by product line for our top customers")
    assert "## Join paths" in system and ctx["join_paths"] > 0
    assert "kna1.KUNNR = vbrk.KUNRG" in system                                 # customer to billing header
    assert "vbrk.VBELN = vbrp.VBELN" in system                                 # header to items, where the product line is
    assert "~" not in system.split("## Join paths")[1].split("##")[0]          # suggestions are never sent
    r = client.post(f"/api/graph/{sap}/entities", headers=H, json={
        "name": "Customer", "synonyms": ["client", "sold-to party"], "description": "Someone we invoice",
        "bindings": [{"table": "KNA1", "key_columns": ["kunnr"], "source_of_truth": True}]})
    assert r.status_code == 200, r.text
    ent = next(x for x in client.get(f"/api/graph/{sap}").json()["entities"] if x["name"] == "Customer")
    assert ent["bindings"] == [{"table": "kna1", "key_columns": ["KUNNR"], "source_of_truth": True}]
    system, _, ctx = _prompt(sap, "How many invoices per client last year?")
    assert "Customer (also called: client, sold-to party): kna1 (key KUNNR)" in system and ctx["entities"] == ["Customer"]
    assert client.post(f"/api/graph/{sap}/entities", headers=H, json={"name": "Customer", "bindings": [{"table": "nope"}]}).status_code == 400
    assert client.delete(f"/api/graph/{sap}/entities/{ent['id']}", headers=H).status_code == 200
    assert not any(x["name"] == "Customer" for x in client.get(f"/api/graph/{sap}").json()["entities"])


def test_a_model_without_confirmed_joins_is_unchanged(admin):
    client = admin[0]
    c = client.post("/api/connections", headers=H, json={"name": "Graph test files", "db_type": "files", "config": {}}).json()
    files = [("uploads", ("shops.csv", b"shop_id,city\n1,Pune\n2,Delhi\n", "text/csv")),
             ("uploads", ("visits.csv", b"visit_id,shop_id,visitors\n1,1,30\n2,2,12\n", "text/csv"))]
    assert client.post(f"/api/connections/{c['id']}/files", headers=H, files=files).status_code == 200
    client.post(f"/api/connections/{c['id']}/sync", headers=H)
    g = client.get(f"/api/graph/{c['id']}").json()
    assert not [e for e in g["edges"] if e["status"] == "confirmed"]          # CSV files: no keys, no verified SQL yet
    assert _find(g["edges"], "visits", ["shop_id"], "shops", ["shop_id"])["status"] == "suggested"
    system, _, ctx = _prompt(c["id"], "visitors by city")
    assert "## Join paths" not in system and ctx["join_paths"] == 0 and ctx["entities"] == []
    assert sorted(ctx["tables"]) == ["shops", "visits"]                        # small schema: every table, as before
    client.delete(f"/api/connections/{c['id']}", headers=H)


@pytest.fixture
def retail_as_shipped(admin):
    """The Retail sample as it ships, before its sample dashboard added verified questions that join orders to customers
    (main.add_sample_dashboards): those are set aside so the orders-customers join is only suggested again, then put back."""
    import json
    from pathlib import Path
    from app.db import SessionLocal
    from app.models import TrainingItem
    retail = _conn("Sample: Retail sales")
    spec = json.loads((Path(__file__).parent.parent / "sample_data" / "sample_dashboards.json").read_text(encoding="utf-8"))
    qs = {q["question"] for d in spec["dashboards"] if d["data_model"] == "Sample: Retail sales" for q in d["questions"] if q.get("sql")}
    with SessionLocal() as db:
        items = db.query(TrainingItem).filter(TrainingItem.connection_id == retail, TrainingItem.question.in_(qs)).all()
        ids = [i.id for i in items if i.status == "approved"]
        for i in items:
            i.status = "pending"
        db.commit()
    admin[0].post(f"/api/graph/{retail}/rebuild", headers=H)
    yield
    with SessionLocal() as db:
        for i in db.query(TrainingItem).filter(TrainingItem.id.in_(ids)):
            i.status = "approved"
        db.commit()
    admin[0].post(f"/api/graph/{retail}/rebuild", headers=H)


def test_steward_decisions_survive_rebuilds(admin, retail_as_shipped):
    client = admin[0]
    retail = _conn("Sample: Retail sales")
    edges = client.get(f"/api/graph/{retail}").json()["edges"]
    s = _find(edges, "orders", ["customer_id"], "customers", ["customer_id"])
    r = client.put(f"/api/graph/edges/{s['id']}", headers=H, json={"action": "confirm", "cardinality": "N:1"
                                                                   if s["left_table"] == "orders" else "1:N"})
    assert r.json()["status"] == "confirmed" and r.json()["decided"]
    rej = _find(edges, "products", ["product_id"], "order_items", ["product_id"])
    client.put(f"/api/graph/edges/{rej['id']}", headers=H, json={"action": "reject"})
    client.post(f"/api/graph/{retail}/rebuild", headers=H)
    after = client.get(f"/api/graph/{retail}").json()["edges"]
    assert _find(after, "orders", ["customer_id"], "customers", ["customer_id"])["status"] == "confirmed"
    assert _find(after, "products", ["product_id"], "order_items", ["product_id"])["status"] == "rejected"   # remembered
    system, _, ctx = _prompt(retail, "revenue by customer")
    assert "orders.customer_id = customers.customer_id  (N:1)" in system or "customers.customer_id = orders.customer_id  (1:N)" in system
    assert "product_id" not in system.split("## Join paths")[1].split("##")[0]

    # a steward's own join; adding the same pair again confirms the existing row instead of duplicating it
    bad = client.post(f"/api/graph/{retail}/edges", headers=H, json={"left_table": "orders", "left_columns": ["nope"],
                                                                      "right_table": "customers", "right_columns": ["customer_id"]})
    assert bad.status_code == 400 and "nope" in bad.json()["detail"]
    mine = client.post(f"/api/graph/{retail}/edges", headers=H, json={"left_table": "order_items", "left_columns": ["order_id"],
                                                                       "right_table": "orders", "right_columns": ["order_id"], "cardinality": "N:1"}).json()
    again = client.post(f"/api/graph/{retail}/edges", headers=H, json={"left_table": "ORDERS", "left_columns": ["ORDER_ID"],
                                                                        "right_table": "order_items", "right_columns": ["order_id"]}).json()
    assert again["id"] == mine["id"] and again["status"] == "confirmed"
    assert client.delete(f"/api/graph/edges/{s['id']}", headers=H).status_code == 400        # not the steward's: reject it
    restored = client.put(f"/api/graph/edges/{rej['id']}", headers=H, json={"action": "restore"}).json()
    assert rej["origin"] == "verified_sql" and restored["status"] == "confirmed" and not restored["decided"]   # back to automatic
    sug = client.put(f"/api/graph/edges/{s['id']}", headers=H, json={"action": "restore"}).json()
    assert sug["status"] == "suggested" and not sug["decided"]
    acts = [a["action"] for a in client.get("/api/admin/audit?action=graph").json()["items"]]
    assert {"graph.edge_confirmed", "graph.edge_rejected", "graph.rebuilt", "graph.edge_restored"} <= set(acts)
    if mine.get("origin") == "steward":
        client.delete(f"/api/graph/edges/{mine['id']}", headers=H)


def test_new_verified_sql_updates_the_graph(admin, retail_as_shipped):
    client = admin[0]
    retail = _conn("Sample: Retail sales")
    before = _find(client.get(f"/api/graph/{retail}").json()["edges"], "orders", ["customer_id"], "customers", ["customer_id"])
    assert before["status"] == "suggested"
    pair = client.post(f"/api/training/{retail}", headers=H, json={
        "kind": "sql_pair", "question": "Orders per customer segment for the graph test",
        "sql": "SELECT c.segment, COUNT(*) FROM orders o JOIN customers c USING (customer_id) GROUP BY 1"}).json()
    e = _find(client.get(f"/api/graph/{retail}").json()["edges"], "orders", ["customer_id"], "customers", ["customer_id"])
    assert e["status"] == "confirmed" and e["origin"] == "verified_sql" and "Orders per customer segment" in e["evidence"][0]
    client.delete(f"/api/training/item/{pair['id']}", headers=H)
    e = _find(client.get(f"/api/graph/{retail}").json()["edges"], "orders", ["customer_id"], "customers", ["customer_id"])
    assert e["status"] == "suggested" and e["origin"] == "names"              # back to a suggestion


def test_only_stewards_of_the_same_company(admin):
    client = admin[0]
    sap = _conn("Sample: SAP Sales & Finance")
    edge = next(e for e in client.get(f"/api/graph/{sap}").json()["edges"] if e["status"] == "confirmed")
    made = client.post("/api/admin/users", headers=H, json={"email": "graph-analyst@test.local", "role": "analyst"}).json()
    analyst = _sign_in("graph-analyst@test.local", made["temporary_password"])
    assert analyst.get(f"/api/graph/{sap}").status_code == 403
    co = client.post("/api/admin/companies", headers=H, json={"name": "Graph Other Co", "admin_email": "boss@graph-other.test",
                                                              "samples": False}).json()
    other = _sign_in("boss@graph-other.test", co["temporary_password"])
    assert other.get(f"/api/graph/{sap}").status_code == 404
    assert other.put(f"/api/graph/edges/{edge['id']}", headers=H, json={"action": "reject"}).status_code == 404
    assert other.post(f"/api/graph/{sap}/rebuild", headers=H).status_code == 404
    client.delete(f"/api/admin/users/{made['id']}", headers=H)


def test_business_style_names_and_join_styles():
    """Excel-style column names ('Customer Code', 'Material No') and joins written in WHERE, without table prefixes,
    or wrapped in TRIM / CAST are all recognised; names differing only in spacing and case are matched."""
    from app import graph
    T = lambda name, cols: {"schema": None, "name": name, "type": "table", "comment": "", "fks": [],
                            "columns": [{"name": c, "type": "VARCHAR", "pk": False} for c in cols]}
    tables = {t["name"]: t for t in (T("sales", ["Invoice No", "Customer Code", "Material No", "Plant", "Region", "Brand"]),
                                     T("customers", ["Customer Code", "Customer Name", "Region"]),
                                     T("materials", ["material_no", "Material Description", "Brand"]),
                                     T("plants", ["Plant", "Plant Name"]))}
    j = lambda sql: [(a["name"], b, c["name"], d) for a, b, c, d in graph.sql_joins(sql, "files", tables)]
    assert j('SELECT 1 FROM sales s, customers c WHERE s."Customer Code" = c."Customer Code" AND c."Region" = \'N\'') == \
        [("sales", ["Customer Code"], "customers", ["Customer Code"])]
    assert j('SELECT 1 FROM sales JOIN materials ON sales."Material No" = material_no') == [("sales", ["Material No"], "materials", ["material_no"])]
    assert j('SELECT 1 FROM sales s JOIN plants p ON TRIM(s."Plant") = CAST(p."Plant" AS VARCHAR)') == [("sales", ["Plant"], "plants", ["Plant"])]
    assert j('SELECT 1 FROM sales s WHERE s."Region" IN (SELECT c."Region" FROM customers c)') == []      # not a join
    sugg = {(e["left_table"], e["right_table"]) for e in graph.name_suggestions(tables, set(), 1)}
    assert sugg == {("customers", "sales"), ("sales", "materials"), ("sales", "plants")}                   # not Region, not Brand
    assert graph.words("CustomerCode") == ["customer", "code"] and graph.keylike("Material No") and not graph.keylike("Region")


def test_the_tab_explains_where_the_joins_come_from(admin):
    client = admin[0]
    c = client.post("/api/connections", headers=H, json={"name": "Graph POC files", "db_type": "files", "config": {}}).json()
    files = [("uploads", ("sales.csv", b"Invoice No,Customer Code,Plant,Value\n1,C1,P1,10\n", "text/csv")),
             ("uploads", ("customers.csv", b"Customer Code,Customer Name,Region\nC1,Acme,North\n", "text/csv")),
             ("uploads", ("plants.csv", b"Plant,Plant Name\nP1,Pune\n", "text/csv"))]
    client.post(f"/api/connections/{c['id']}/files", headers=H, files=files)
    client.post(f"/api/connections/{c['id']}/sync", headers=H)
    f = client.get(f"/api/graph/{c['id']}").json()["found"]
    assert f["file_based"] and f["foreign_keys"] == 0 and f["examples"] == 0
    client.post(f"/api/training/{c['id']}", headers=H, json={"kind": "sql_pair", "question": "Value by region",
        "sql": 'SELECT c."Region", SUM(s."Value") FROM sales s, customers c WHERE s."Customer Code" = c."Customer Code" GROUP BY 1'})
    client.post(f"/api/training/{c['id']}", headers=H, json={"kind": "sql_pair", "question": "Customers with sales in Pune",
        "sql": 'SELECT c."Customer Name" FROM customers c WHERE EXISTS (SELECT 1 FROM sales s WHERE s."Customer Code" = c."Customer Code")'})
    g = client.get(f"/api/graph/{c['id']}").json()
    assert _find(g["edges"], "sales", ["Customer Code"], "customers", ["Customer Code"])["status"] == "confirmed"
    assert _find(g["edges"], "sales", ["Plant"], "plants", ["Plant"])["status"] == "suggested"
    f = g["found"]
    assert f["examples"] == 2 and f["examples_with_joins"] == 1 and f["joins_not_read"] == ["Customers with sales in Pune"]
    client.delete(f"/api/connections/{c['id']}", headers=H)


def test_a_table_shows_its_structure_and_definition(admin):
    """Clicking a table in the diagram: its columns with types, keys and links, what the field dictionary says about it and each
    column, the entities stored in it, the approved measures built on it, the notes that mention it, its joins. No row data;
    stewards of the same company only."""
    from tests.test_reports import _login
    c, _, _ = admin
    fm = next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")
    d = c.get(f"/api/graph/{fm['id']}/tables/invoices").json()
    cols = {x["name"]: x for x in d["columns"]}
    assert {"invoice_no", "invoice_date", "customer_id", "status"} <= set(cols)
    assert d["dictionary"][0].startswith("invoices: one row per sales invoice")
    assert cols["status"]["description"].startswith("Issued or Cancelled") and cols["net_amount"]["description"] == "before GST, INR"
    assert {"payments.invoice_no", "invoice_lines.invoice_no"} <= {x.lower() for x in cols["invoice_no"]["links_to"]}   # confirmed joins
    assert any(e["name"] == "Invoice" for e in d["entities"])
    assert any(m["key"] == "net_sales" and m["fields"] == ["status"] for m in d["measures"])
    assert d["joins"] and d["notes"]
    assert "INV-" not in str(d)                                                                   # names and meanings, never rows
    sap = next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: SAP Sales & Finance")
    k = c.get(f"/api/graph/{sap['id']}/tables/KNA1").json()
    assert k["name"] == "kna1" and k["dictionary"][0].startswith("kna1  Customer master")
    assert {x["name"]: x["description"] for x in k["columns"]}["NAME1"] == "customer name"
    assert c.get(f"/api/graph/{fm['id']}/tables/nope").status_code == 404
    a, _ = _login(c, "graph-table-analyst@test.local")
    assert a.get(f"/api/graph/{fm['id']}/tables/invoices").status_code == 403
    made = c.post("/api/admin/companies", headers=H, json={"name": "Iota Graph Ltd", "admin_email": "boss@iota.test", "admin_name": "Io Iota", "samples": False}).json()
    other = _sign_in("boss@iota.test", made["temporary_password"])
    assert other.get(f"/api/graph/{fm['id']}/tables/invoices").status_code == 404
