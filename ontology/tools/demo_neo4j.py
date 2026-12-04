"""Sets up a ready-made demo: the sample ontology ("Retail order management") with a data source of sample shop data,
its knowledge graph built, and (optionally) the graph copied to a Neo4j database - so the connection can be tested end to end.

Run it on the machine where OntoStudio runs, with OntoStudio running:

    py tools/demo_neo4j.py --admin-email you@company.com
    py tools/demo_neo4j.py --admin-email you@company.com --neo4j-uri neo4j://127.0.0.1:7687 --neo4j-user neo4j --neo4j-database neo4j

It asks for the OntoStudio admin password and the Neo4j password (or reads ONTO_ADMIN_PASSWORD / NEO4J_PASSWORD).
Only the standard library is used. Safe to run again: what exists is reused and the copy is refreshed.
It writes only into OntoStudio (and, with --neo4j-uri, into the Neo4j database under graph id "o<ontology id>"). Nothing else is touched."""
import argparse
import getpass
import http.cookiejar
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
import uuid

NAME_DS, NAME_STORE, ONTOLOGY = "Demo shop data (CSV)", "Demo Neo4j", "Sample: Retail order management"


def shop_files():
    random.seed(7)
    tiers, status = ["Gold", "Silver", "Bronze"], ["Placed", "Paid", "Shipped", "Delivered"]
    cust = "customer_id,full_name,loyalty_tier,customer_since\n" + "".join(
        f"{i},Customer {i:03d},{tiers[i % 3]},202{i % 5}-0{i % 9 + 1}-1{i % 9}\n" for i in range(1, 41))
    prods = "product_id,sku,product_name,category\n" + "".join(f"{i},SKU{i:03d},Product {i},{['Home', 'Garden', 'Toys'][i % 3]}\n" for i in range(1, 16))
    orders = "order_id,order_no,customer_id,order_date,order_total,order_status\n" + "".join(
        f"{i},O-{i:04d},{random.randint(1, 40)},2025-03-{i % 28 + 1:02d},{round(random.uniform(10, 400), 2)},{status[i % 4]}\n" for i in range(1, 121))
    lines = "line_id,order_id,product_id,quantity,unit_price\n" + "".join(
        f"{i},{i % 120 + 1},{random.randint(1, 15)},{i % 4 + 1},{round(random.uniform(5, 60), 2)}\n" for i in range(1, 301))
    return [("customers.csv", cust), ("orders.csv", orders), ("order_lines.csv", lines), ("products.csv", prods)]


class Api:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def call(self, method, path, body=None, files=None):
        headers = {"X-Requested-With": "fetch"}
        data = None
        if files:
            b = uuid.uuid4().hex
            headers["Content-Type"] = "multipart/form-data; boundary=" + b
            data = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="files"; filename="{n}"\r\nContent-Type: text/csv\r\n\r\n{c}\r\n'.encode() for n, c in files)
            data += f'--{b}\r\nContent-Disposition: form-data; name="paths"\r\n\r\n{json.dumps([n for n, _ in files])}\r\n--{b}--\r\n'.encode()
        elif body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.op.open(req, timeout=120) as r:
                return json.loads(r.read() or "null")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read()).get("detail", "")
            except Exception:
                msg = ""
            raise SystemExit(f"\nFailed: {method} {path} -> {e.code} {msg}")
        except urllib.error.URLError as e:
            raise SystemExit(f"\nCannot reach OntoStudio at {self.base} ({e.reason}). Is it running?")

    def wait(self, job, what):
        print(f"  {what} ", end="", flush=True)
        while True:
            j = self.call("GET", f"/api/jobs/{job['id']}")
            if j["status"] in ("done", "error", "cancelled"):
                print(j["status"])
                if j["status"] != "done":
                    raise SystemExit(f"\n{what} did not finish: {j.get('error') or j['status']}")
                return j
            print(".", end="", flush=True)
            time.sleep(1)


def main():
    a = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    a.add_argument("--url", default="http://127.0.0.1:8000")
    a.add_argument("--admin-email", required=True)
    a.add_argument("--neo4j-uri", help="e.g. neo4j://127.0.0.1:7687 (leave out to build the graph only)")
    a.add_argument("--neo4j-user", default="neo4j")
    a.add_argument("--neo4j-database", default="neo4j")
    a = a.parse_args()
    pw = os.environ.get("ONTO_ADMIN_PASSWORD") or getpass.getpass("OntoStudio admin password: ")
    npw = ""
    if a.neo4j_uri:
        npw = os.environ.get("NEO4J_PASSWORD") or getpass.getpass("Neo4j password: ")
    api = Api(a.url)
    print("Signing in…")
    try:
        api.call("POST", "/api/auth/login", {"email": a.admin_email.strip(), "password": pw})
    except SystemExit as e:
        if "401" in str(e) or "423" in str(e):
            raise SystemExit(f"\nSign-in refused for '{a.admin_email.strip()}' (password of {len(pw)} characters received).\n"
                             "  - Is that exactly the email you sign in with? Check it in the browser under Admin > Users.\n"
                             "  - A password typed or pasted at the hidden prompt can be mis-read on Windows. Instead run:\n"
                             "        set ONTO_ADMIN_PASSWORD=your-password\n"
                             "    then the same command again (no prompt appears).\n"
                             "  - Several wrong tries lock the account for a few minutes (message 423): wait, then retry.")
        raise

    lib = api.call("GET", "/api/library")
    o = next((x for x in lib["ontologies"] if x["name"] == ONTOLOGY), None)
    if not o:
        raise SystemExit(f'The sample ontology "{ONTOLOGY}" was not found in the library (it is installed on first start).')
    oid = o["id"]
    print(f"Ontology: {ONTOLOGY} (#{oid})")

    ds = next((d for d in api.call("GET", "/api/datasources")["items"] if d["name"] == NAME_DS), None) if True else None
    if not ds:
        ds = api.call("POST", "/api/datasources", {"name": NAME_DS, "kind": "files", "description": "Generated sample data: customers, products, orders and order lines.", "visibility": "shared"})
        r = api.call("POST", f"/api/datasources/{ds['id']}/files", files=shop_files())
        print(f"Data source: added {len(r['added'])} files")
    else:
        print(f"Data source: {NAME_DS} exists")
    try:
        api.call("POST", f"/api/ontologies/{oid}/datasources", {"data_source_id": ds["id"]})
    except SystemExit:
        pass                                                   # already linked
    m = api.call("POST", f"/api/ontologies/{oid}/graph/match", {})
    print(f"Mapping: {m['matched']} classes matched by name")
    api.wait(api.call("POST", f"/api/ontologies/{oid}/graph/build"), "Building the knowledge graph")
    g = api.call("GET", f"/api/ontologies/{oid}/graph")
    print(f"Graph built: {g['stats']['records']} records, {g['stats']['facts']} facts")

    if a.neo4j_uri:
        st = api.call("GET", "/api/admin/graph-stores")
        st = next((s for s in (st["items"] if isinstance(st, dict) else st) if s["name"] == NAME_STORE), None)
        body = {"name": NAME_STORE, "uri": a.neo4j_uri, "username": a.neo4j_user, "password": npw, "database": a.neo4j_database}
        st = api.call("PUT", f"/api/admin/graph-stores/{st['id']}", body) if st else api.call("POST", "/api/admin/graph-stores", body)
        t = api.call("POST", f"/api/admin/graph-stores/{st['id']}/test")
        print("Neo4j:", json.dumps(t)[:300])
        if not t.get("ok", True):
            raise SystemExit("\nNeo4j did not accept the connection - fix the address / user / password and run again.")
        api.call("PUT", f"/api/ontologies/{oid}/graph/neo4j", {"store_id": st["id"], "auto": True})
        j = api.wait(api.call("POST", f"/api/ontologies/{oid}/graph/neo4j/deploy"), "Copying the graph to Neo4j")
        print("Copied:", json.dumps(j.get("result"))[:300])
        print(f"\nDone. In Neo4j Browser try:\n  MATCH (n:Entity {{kg: 'o{oid}'}}) RETURN labels(n), n.name LIMIT 25\n"
              f"or in OntoStudio: open the ontology > Knowledge graph > Ask Neo4j (Cypher).")
    else:
        print("\nDone (graph built; re-run with --neo4j-uri to copy it to Neo4j).")


if __name__ == "__main__":
    sys.exit(main())
