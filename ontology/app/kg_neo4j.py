"""Deploying a knowledge graph to Neo4j.

The graph is built as before (kg.py -> an embedded RDF store); this module copies it, read-only, into a Neo4j database
as a labelled property graph, with the official Python driver:

  * every record is a node `(:Entity:<Class>:<Ancestor>...)` with `kg` (which graph it belongs to), `iri` (its identifier,
    unique per graph), `name`, its attributes under the property's id, `aliases` and, for facts read from documents,
    `evidence` (quote, document, page);
  * every relationship is a relationship of the property's name in capitals (`PLACED_BY`); of a pair of inverse
    properties only one direction is stored (the other is the same line read backwards);
  * a facts-from-documents record points to the `(:Entity:Document)` it was read in with `DERIVED_FROM`;
  * the ontology is written in beside the data as a small schema layer - `(:OntClass)-[:SUBCLASS_OF]->(:OntClass)`,
    `(:OntClass)-[:HAS_PROPERTY]->(:OntProperty)`, `(:OntRelationship)-[:FROM|TO]->(:OntClass)` and one `(:OntGraph)` -
    so that a person or an AI that writes Cypher can learn what the graph means (names, definitions, synonyms,
    directions) from the database itself.

Every node and relationship of this module carries the graph's id (`kg` = "o<ontology id>"), so several graphs can share one
database and a graph can be replaced or removed without touching another. A redeploy updates in place, then removes
what the new build no longer has. Values travel as query parameters, never inside query text; names that become labels,
relationship types or property keys are reduced to letters, digits and underscores.

Nothing here reads a data source or a model: it only copies what the built graph already holds (personal columns were
left out when it was built). The password of the server is encrypted at rest and never returned by an API.
"""
import datetime as dt
import logging
import re
import time
import uuid

from . import config, kg, onto, security
from .kg import GraphError

log = logging.getLogger("ontostudio")

SCHEMES = ("neo4j", "neo4j+s", "neo4j+ssc", "bolt", "bolt+s", "bolt+ssc")
BATCH = 2000
SWEEP = 5000
RESERVED_LABELS = {"Entity", "Document", "OntGraph", "OntClass", "OntProperty", "OntRelationship"}
RESERVED_KEYS = {"kg", "iri", "name", "aliases", "evidence", "_b", "_c"}
RDF_TYPE, LABEL = kg.RDF_TYPE, kg.LABEL
ALT = "http://www.w3.org/2004/02/skos/core#altLabel"
DERIVED = "http://www.w3.org/ns/prov#wasDerivedFrom"
_INTS = {"integer", "int", "long", "short", "byte", "nonNegativeInteger", "positiveInteger", "negativeInteger", "nonPositiveInteger",
         "unsignedInt", "unsignedLong", "unsignedShort", "unsignedByte"}
_FLOATS = {"decimal", "double", "float"}


class Neo4jError(GraphError):
    """Something a person can act on (server not reachable, wrong password, ...)."""


# ---- names ------------------------------------------------------------------------------------------------------
def ident(x: str) -> str:
    s = re.sub(r"[^0-9A-Za-z_]", "", str(x or "")) or "X"
    return "_" + s if s[0].isdigit() else s


def _unique(name: str, used: set) -> str:
    out, n = name, 2
    while out in used:
        out, n = f"{name}_{n}", n + 1
    used.add(out)
    return out


def rel_type(label: str, pid: str) -> str:
    s = re.sub(r"[^0-9A-Za-z]+", "_", label or "").strip("_").upper() or ident(pid).upper()
    return "R_" + s if s[0].isdigit() else s


def names(c: dict) -> dict:
    """Neo4j names of the ontology's classes (labels), attributes (property keys) and relationships (types)."""
    ix = onto.index(c)
    used_l, used_k, used_r = set(RESERVED_LABELS), set(RESERVED_KEYS), set()
    cls = {k: _unique(ident(k), used_l) for k in ix["classes"]}
    data, rel = {}, {}
    for pid, p in ix["props"].items():
        if p["kind"] == "data":
            data[pid] = _unique(ident(pid), used_k)
        else:
            rel[pid] = _unique(rel_type(p["label"], pid), used_r)
    return {"cls": cls, "data": data, "rel": rel}


def stored_direction(ix: dict, pid: str) -> bool:
    """Of two inverse properties only one is written (the one whose id sorts first); the other reads the same lines backwards."""
    inv = ix["props"][pid].get("inverse")
    return not (inv and inv in ix["props"] and inv < pid)


# ---- connection ------------------------------------------------------------------------------------------------
def check_uri(uri: str) -> str:
    uri = (uri or "").strip()
    m = re.match(r"^([a-z0-9+]+)://([^/\s]+)$", uri)
    if not m or m.group(1) not in SCHEMES:
        raise Neo4jError("The address must look like neo4j://127.0.0.1:7687 or bolt://server:7687 (neo4j, neo4j+s, bolt or bolt+s), with no path.")
    return uri


def open_driver(store):
    try:
        import neo4j
    except ImportError:
        raise Neo4jError("The Neo4j driver is not installed on this server. Install it with: pip install neo4j")
    try:
        pw = security.decrypt(store.password_enc) if store.password_enc else ""
    except ValueError:
        raise Neo4jError("The stored Neo4j password cannot be read (the server key changed). Enter the password again under Admin > Graph stores.")
    return neo4j.GraphDatabase.driver(check_uri(store.uri), auth=(store.username, pw), connection_timeout=10, connection_acquisition_timeout=30)


def explain(e: Exception, store) -> str:
    kind, code = type(e).__name__, str(getattr(e, "code", "") or "")
    if kind == "AuthError":
        return "Neo4j refused the user name or password."
    if kind in ("ServiceUnavailable", "SessionExpired", "DriverError") or "ConnectionRefused" in kind:
        return f"Could not reach Neo4j at {store.uri}. Is the instance running (in Neo4j Desktop it must show RUNNING) and is the address right?"
    if "DatabaseNotFound" in code:
        return f"The database “{store.database}” does not exist on this server."
    if "Forbidden" in code or "Security" in code:
        return "This Neo4j user is not allowed to do that (it needs permission to read and write the database)."
    return "Neo4j reported: " + re.sub(r"\s+", " ", str(e))[:300]


def check(store) -> dict:
    """Connect, read the server's name and version and see whether this user can write (a test transaction that is rolled back)."""
    drv = open_driver(store)
    try:
        drv.verify_connectivity()
        with drv.session(database=store.database) as s:
            row = s.run("CALL dbms.components() YIELD name, versions, edition RETURN name, versions[0] AS version, edition").single()
            tx = s.begin_transaction()
            try:
                tx.run("CREATE (:_OntoStudioProbe)").consume()
                can_write = True
            except Exception:                                  # noqa: BLE001 - a read-only user
                can_write = False
            finally:
                tx.rollback()
        return {"ok": True, "server": f"{row['name']} {row['version']} ({row['edition']})", "database": store.database, "can_write": can_write}
    except Neo4jError:
        raise
    except Exception as e:                                     # noqa: BLE001
        raise Neo4jError(explain(e, store))
    finally:
        drv.close()


# ---- values -----------------------------------------------------------------------------------------------------
def py(lit):
    """An RDF literal as a Python value the driver can send (numbers, booleans and dates stay typed)."""
    kind = lit.datatype.value.rsplit("#", 1)[-1] if lit.datatype is not None else "string"
    v = lit.value
    try:
        if kind in _INTS:
            n = int(v)
            return n if abs(n) < 2 ** 62 else v
        if kind in _FLOATS:
            return float(v)
        if kind == "boolean":
            return v.strip().lower() in ("true", "1")
        if kind == "date":
            return dt.date.fromisoformat(v[:10])
        if kind == "dateTime":
            return dt.datetime.fromisoformat(v)
    except ValueError:
        pass
    return v


# ---- writing ----------------------------------------------------------------------------------------------------
class _Run:
    """One Neo4j session with the helpers the passes share."""

    def __init__(self, drv, store, kgid: str, build: str, check, stage):
        self.s = drv.session(database=store.database)
        self.kgid, self.b, self.check, self.stage = kgid, build, check, stage
        self.sent = 0

    def close(self):
        self.s.close()

    def write(self, q: str, **p):
        self.check()
        self.s.execute_write(lambda tx: tx.run(q, kg=self.kgid, b=self.b, **p).consume())

    def count(self, q: str, **p) -> int:
        self.check()
        return int(self.s.execute_write(lambda tx: tx.run(q, kg=self.kgid, b=self.b, **p).single()[0]) or 0)

    def sweep(self, q: str, **p) -> int:
        total = 0
        while True:
            n = self.count(q, **p)
            total += n
            if n < SWEEP:
                return total

    def rows(self, q: str, rows: list, **p):
        if rows:
            self.write(q, rows=rows, **p)
            self.sent += len(rows)


def _flush_each(buckets: dict, run: _Run, build_q, force: bool = False):
    for key in list(buckets):
        if force or len(buckets[key]) >= BATCH:
            run.rows(build_q(key), buckets[key])
            buckets[key] = []


def deploy(db, o, rec, store, stage, check, user_email: str = "") -> dict:
    """Copy the built graph of `o` into the Neo4j database of `store`. -> what was deployed."""
    import pyoxigraph as px
    t0 = time.time()
    c = o.content
    ix = onto.index(c)
    nm = names(c)
    ns, base = c["meta"]["namespace"], kg.data_base(c)
    if kg.is_live(rec) or not rec.store or rec.status != "ready":
        raise Neo4jError("Only a built, stored knowledge graph can be deployed to Neo4j. Build it first (a live graph keeps nothing to copy).")
    path = config.GRAPHS_DIR / rec.store
    if not path.is_dir():
        raise Neo4jError("The knowledge graph's files are missing. Build it again.")
    kgid, build = f"o{o.id}", uuid.uuid4().hex[:12]
    ext = rec.extracted or {}
    N, L = px.NamedNode, px.Literal
    cls_label = {ns + k: v for k, v in nm["cls"].items()}
    indiv = {ns + k for k in ix["individuals"]}

    def mine(iri: str) -> bool:
        return iri.startswith(base) or iri in indiv

    drv = open_driver(store)
    src = None
    run = None
    try:
        drv.verify_connectivity()
        run = _Run(drv, store, kgid, build, check, stage)
        stage("Preparing the Neo4j database", 3)
        run.write("CREATE CONSTRAINT onto_entity_key IF NOT EXISTS FOR (n:Entity) REQUIRE (n.kg, n.iri) IS UNIQUE")
        run.write("CREATE INDEX onto_entity_name IF NOT EXISTS FOR (n:Entity) ON (n.name)")
        src = px.Store.read_only(str(path))

        # A. one node per record, labelled with its class and every ancestor class
        stage("Writing records", 6)
        buckets: dict = {}
        q_nodes = lambda lab: (   # noqa: E731 - lab is reduced to [A-Za-z0-9_] by names()
            "UNWIND $rows AS i MERGE (n:Entity {kg: $kg, iri: i}) "
            "FOREACH (ignore IN CASE WHEN n._b = $b THEN [] ELSE [1] END | SET n = {kg: $kg, iri: i, _b: $b, _c: []}) "
            f"SET n:`{lab}`, n._c = n._c + ['{lab}']")
        for q in src.quads_for_pattern(None, N(RDF_TYPE), None):
            lab = cls_label.get(q.object.value) if isinstance(q.object, N) else None
            if lab and isinstance(q.subject, N) and mine(q.subject.value):
                buckets.setdefault(lab, []).append(q.subject.value)
                if len(buckets[lab]) >= BATCH:
                    _flush_each(buckets, run, q_nodes)
                    stage(f"Writing records: {run.sent:,} so far", 6 + min(24, run.sent // 5000))
        _flush_each(buckets, run, q_nodes, force=True)
        docs = {}                                                # documents the facts were read from
        for q in src.quads_for_pattern(None, N(DERIVED), None):
            if isinstance(q.object, N) and q.object.value.startswith(base + "document/"):
                key = q.object.value[len(base + "document/"):]
                docs[q.object.value] = (ext.get("documents", {}).get(key) or {}).get("name") or key
        run.rows("UNWIND $rows AS r MERGE (n:Entity:Document {kg: $kg, iri: r.i}) SET n = {kg: $kg, iri: r.i, _b: $b, name: r.name, _c: []}",
                 [{"i": i, "name": n} for i, n in docs.items()])

        # B. names, attributes and aliases
        stage("Writing attributes", 32)
        singles = [(ns + pid, key, True) for pid, key in nm["data"].items() if ix["props"][pid]["cardinality"] in ("0..1", "1")]
        multis = [(ns + pid, key, False) for pid, key in nm["data"].items() if ix["props"][pid]["cardinality"] not in ("0..1", "1")]
        for iri_p, key, single in singles + multis + [(LABEL, "name", True), (ALT, "aliases", False)]:
            rows = []
            q_val = ("UNWIND $rows AS r MATCH (n:Entity {kg: $kg, iri: r.i}) " +
                     (f"SET n.`{key}` = r.v" if single else f"SET n.`{key}` = coalesce(n.`{key}`, []) + [r.v]"))
            for q in src.quads_for_pattern(None, N(iri_p), None):
                if isinstance(q.object, L) and isinstance(q.subject, N) and mine(q.subject.value):
                    v = py(q.object)
                    rows.append({"i": q.subject.value, "v": v if single else str(q.object.value)})
                    if len(rows) >= BATCH:
                        run.rows(q_val, rows)
                        rows = []
            run.rows(q_val, rows)
        stage("Writing evidence from documents", 55)
        ev_rows = []
        for e in ext.get("entities", []):
            if e.get("status") != "accepted" or e.get("class") not in ix["classes"]:
                continue
            ev = []
            for m in e.get("mentions", [])[:5]:
                nm_ = (ext.get("documents", {}).get(m["doc"]) or {}).get("name") or m["doc"]
                ev.append(f"“{str(m.get('quote', ''))[:300]}” — {nm_}" + (f", page {m['page']}" if m.get("page") else ""))
            if ev:
                ev_rows.append({"i": f"{base}doc/{e['id']}", "ev": ev})
        for i in range(0, len(ev_rows), BATCH):
            run.rows("UNWIND $rows AS r MATCH (n:Entity {kg: $kg, iri: r.i}) SET n.evidence = r.ev", ev_rows[i:i + BATCH])

        # C. relationships
        stage("Writing relationships", 60)
        n_rel_rows = 0
        todo = [(ns + pid, typ) for pid, typ in nm["rel"].items() if stored_direction(ix, pid)] + [(DERIVED, "DERIVED_FROM")]
        for k, (iri_p, typ) in enumerate(todo):
            q_rel = ("UNWIND $rows AS r MATCH (a:Entity {kg: $kg, iri: r.a}) MATCH (b:Entity {kg: $kg, iri: r.b}) "
                     f"MERGE (a)-[x:`{typ}`]->(b) SET x._b = $b")
            rows = []
            for q in src.quads_for_pattern(None, N(iri_p), None):
                if isinstance(q.object, N) and isinstance(q.subject, N) and mine(q.subject.value) and (mine(q.object.value) or q.object.value in docs):
                    rows.append({"a": q.subject.value, "b": q.object.value})
                    if len(rows) >= BATCH:
                        run.rows(q_rel, rows)
                        n_rel_rows += len(rows)
                        rows = []
                        stage(f"Writing relationships: {n_rel_rows:,} so far", 60 + int(25 * k / max(1, len(todo))))
            run.rows(q_rel, rows)
            n_rel_rows += len(rows)

        # D. what an earlier deployment of this graph had and this build does not
        stage("Removing what the new version no longer has", 87)
        run.sweep(f"MATCH (:Entity {{kg: $kg}})-[r]->() WHERE r._b IS NOT NULL AND r._b <> $b WITH r LIMIT {SWEEP} DELETE r RETURN count(*)")
        run.sweep(f"MATCH (n:Entity {{kg: $kg}}) WHERE n._b <> $b WITH n LIMIT {SWEEP} DETACH DELETE n RETURN count(*)")
        for lab in nm["cls"].values():
            run.sweep(f"MATCH (n:`{lab}` {{kg: $kg}}) WHERE NOT '{lab}' IN n._c WITH n LIMIT {SWEEP} REMOVE n:`{lab}` RETURN count(*)")
        run.sweep(f"MATCH (n:Entity {{kg: $kg}}) WHERE n._c IS NOT NULL WITH n LIMIT {SWEEP} REMOVE n._c RETURN count(*)")
        nodes = run.count("MATCH (n:Entity {kg: $kg}) RETURN count(n)")
        rels = run.count("MATCH (:Entity {kg: $kg})-[r]->(:Entity) RETURN count(r)")

        # E. the ontology, beside the data
        stage("Writing the ontology as a schema layer", 94)
        _schema(run, o, rec, ix, nm, nodes, rels, build)
        stage("Finished", 99)
    except Neo4jError:
        raise
    except GraphError:
        raise
    except Exception as e:                                     # noqa: BLE001 - driver errors become plain sentences; others are logged
        if type(e).__module__.startswith("neo4j"):
            log.warning("Neo4j deployment failed: %s", e)
            raise Neo4jError(explain(e, store))
        raise
    finally:
        src = None
        if run:
            run.close()
        drv.close()
    return {"at": dt.datetime.now(dt.timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds"), "store_id": store.id, "store": store.name,
            "database": store.database, "kg": kgid, "build": build, "nodes": nodes, "relationships": rels,
            "built_at": rec.built_at.isoformat() if rec.built_at else None, "graph_version": o.version, "seconds": round(time.time() - t0, 1), "by": user_email}


def _schema(run: _Run, o, rec, ix: dict, nm: dict, nodes: int, rels: int, build: str):
    c = o.content
    stats = rec.stats or {}
    mod = {m["id"]: m["name"] for m in c["modules"]}
    for lab in ("OntGraph", "OntClass", "OntProperty", "OntRelationship"):
        run.sweep(f"MATCH (n:`{lab}` {{kg: $kg}}) WITH n LIMIT {SWEEP} DETACH DELETE n RETURN count(*)")
    run.write("CREATE (:OntGraph {kg: $kg, name: $name, domain: $domain, ontology_id: $oid, ontology_version: $ver, namespace: $ns, nodes: $nodes, "
              "relationships: $rels, build: $b, deployed_at: datetime()})",
              name=c["meta"]["name"], domain=c["meta"].get("domain", "") or "", oid=o.id, ver=o.version, ns=c["meta"]["namespace"], nodes=nodes, rels=rels)
    classes = [{"id": k, "label": nm["cls"][k], "title": v["label"], "definition": v["definition"] or "", "synonyms": list(v["synonyms"]),
                "module": mod.get(v["module"], ""), "abstract": bool(v["abstract"]), "parent": v["parent"] or "",
                "records": int((stats.get("classes") or {}).get(k, 0))} for k, v in ix["classes"].items()]
    run.rows("UNWIND $rows AS r CREATE (:OntClass {kg: $kg, id: r.id, label: r.label, title: r.title, definition: r.definition, synonyms: r.synonyms, "
             "module: r.module, abstract: r.abstract, records: r.records})", classes)
    run.rows("UNWIND $rows AS r WITH r WHERE r.parent <> '' MATCH (a:OntClass {kg: $kg, id: r.id}) MATCH (b:OntClass {kg: $kg, id: r.parent}) "
             "CREATE (a)-[:SUBCLASS_OF]->(b)", classes)
    data = [{"id": pid, "key": nm["data"][pid], "title": p["label"], "datatype": str(p["range"]).rsplit("#", 1)[-1].replace("xsd:", ""),
             "definition": p["definition"] or "", "cardinality": p["cardinality"], "domain": p["domain"],
             "records": int((stats.get("properties") or {}).get(pid, 0))} for pid, p in ix["props"].items() if p["kind"] == "data"]
    run.rows("UNWIND $rows AS r MATCH (c:OntClass {kg: $kg, id: r.domain}) CREATE (c)-[:HAS_PROPERTY]->(:OntProperty {kg: $kg, id: r.id, key: r.key, "
             "title: r.title, datatype: r.datatype, definition: r.definition, cardinality: r.cardinality, domain: r.domain, records: r.records})", data)
    rel = []
    for pid, p in ix["props"].items():
        if p["kind"] != "object":
            continue
        inv = p.get("inverse") if p.get("inverse") in ix["props"] else ""
        rel.append({"id": pid, "type": nm["rel"][pid], "title": p["label"], "definition": p["definition"] or "", "cardinality": p["cardinality"],
                    "domain": p["domain"], "range": p["range"], "stored": stored_direction(ix, pid), "inverse": inv,
                    "inverse_type": nm["rel"].get(inv, ""), "records": int((stats.get("properties") or {}).get(pid, 0))})
    run.rows("UNWIND $rows AS r MATCH (a:OntClass {kg: $kg, id: r.domain}) MATCH (b:OntClass {kg: $kg, id: r.range}) "
             "CREATE (x:OntRelationship {kg: $kg, id: r.id, type: r.type, title: r.title, definition: r.definition, cardinality: r.cardinality, "
             "stored: r.stored, inverse: r.inverse, inverse_type: r.inverse_type, records: r.records}) CREATE (x)-[:FROM]->(a) CREATE (x)-[:TO]->(b)", rel)


def remove(store, kgid: str, check, stage) -> dict:
    """Delete everything of one graph (and nothing else) from the Neo4j database."""
    drv = open_driver(store)
    run = None
    try:
        drv.verify_connectivity()
        run = _Run(drv, store, kgid, "-", check, stage)
        stage("Removing relationships", 20)
        run.sweep(f"MATCH (:Entity {{kg: $kg}})-[r]->() WITH r LIMIT {SWEEP} DELETE r RETURN count(*)")
        stage("Removing records", 50)
        gone = run.sweep(f"MATCH (n:Entity {{kg: $kg}}) WITH n LIMIT {SWEEP} DETACH DELETE n RETURN count(*)")
        stage("Removing the schema layer", 90)
        for lab in ("OntGraph", "OntClass", "OntProperty", "OntRelationship"):
            run.sweep(f"MATCH (n:`{lab}` {{kg: $kg}}) WITH n LIMIT {SWEEP} DETACH DELETE n RETURN count(*)")
        return {"removed_nodes": gone}
    except Neo4jError:
        raise
    except Exception as e:                                     # noqa: BLE001
        if type(e).__module__.startswith("neo4j"):
            raise Neo4jError(explain(e, store))
        raise
    finally:
        if run:
            run.close()
        drv.close()
