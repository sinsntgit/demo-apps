"""Read-only Neo4j connector. Standalone: depends only on the `neo4j` driver and app/cypherguard.py,
so the ontology builder can reuse both files as they are.

Every call opens a READ transaction (`READ_ACCESS`), with a server-side timeout, a row cap and a
cap on graph size. The server rejects writes in a read transaction; the guard (cypherguard) also
refuses what a read transaction would still allow (LOAD CSV, apoc.*, ...). The few fixed
statements in this file (schema, neighbours, details) are written here, never built from user text:
ids and limits are always passed as parameters.
"""
import json
import threading
import time

ALLOWED_SCHEMES = ("neo4j", "neo4j+s", "neo4j+ssc", "bolt", "bolt+s", "bolt+ssc")
MAX_GRAPH_NODES = 300
MAX_GRAPH_RELS = 600

_drivers: dict = {}
_lock = threading.Lock()


class Neo4jError(Exception):
    pass


def _lib():
    try:
        import neo4j
        return neo4j
    except ImportError:
        raise Neo4jError("The Neo4j driver is not installed on the server (pip install neo4j).")


def _uri(cfg: dict) -> str:
    uri = (cfg.get("uri") or "").strip()
    if not uri:
        raise Neo4jError("Enter the Neo4j address, for example neo4j://127.0.0.1:7687.")
    if "://" not in uri or uri.split("://", 1)[0].lower() not in ALLOWED_SCHEMES:
        raise Neo4jError("The address must start with one of: " + ", ".join(s + "://" for s in ALLOWED_SCHEMES) + ".")
    return uri


def _driver(cfg: dict):
    lib = _lib()
    uri = _uri(cfg)
    user, pw = (cfg.get("username") or "").strip(), cfg.get("password") or ""
    key = (uri, user, pw)
    with _lock:
        d = _drivers.get(key)
        if d is None:
            auth = lib.basic_auth(user, pw) if user else None
            d = lib.GraphDatabase.driver(uri, auth=auth, connection_timeout=10, max_connection_lifetime=1800,
                                         notifications_min_severity="OFF")
            _drivers[key] = d
        return d


def forget():
    with _lock:
        for d in _drivers.values():
            try:
                d.close()
            except Exception:
                pass
        _drivers.clear()


def clean_error(e: Exception) -> str:
    msg = str(getattr(e, "message", None) or e)
    return msg.strip()[:800]


def _session(cfg):
    lib = _lib()
    db = (cfg.get("database") or "").strip() or None
    return _driver(cfg).session(database=db, default_access_mode=lib.READ_ACCESS)


# ---- values ------------------------------------------------------------------------
def _plain(v):
    """A JSON-safe copy of a property / cell value."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if v == v and v not in (float("inf"), float("-inf")) else None
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v[:200]]
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (bytes, bytearray)):
        return "0x" + bytes(v)[:32].hex()
    return str(v)[:2000]


def _node_dict(n) -> dict:
    return {"id": n.element_id, "labels": sorted(n.labels), "props": {k: _plain(v) for k, v in dict(n).items()}}


def _rel_dict(r) -> dict:
    return {"id": r.element_id, "type": r.type, "start": r.start_node.element_id, "end": r.end_node.element_id,
            "props": {k: _plain(v) for k, v in dict(r).items()}}


class _Graph:
    def __init__(self, max_nodes=MAX_GRAPH_NODES, max_rels=MAX_GRAPH_RELS):
        self.nodes: dict = {}
        self.rels: dict = {}
        self.max_nodes, self.max_rels = max_nodes, max_rels
        self.truncated = False

    def add_node(self, n):
        if n.element_id in self.nodes:
            if n.labels or dict(n):          # replace a stub with a full node
                self.nodes[n.element_id] = _node_dict(n)
            return
        if len(self.nodes) >= self.max_nodes:
            self.truncated = True
            return
        self.nodes[n.element_id] = _node_dict(n)

    def add_rel(self, r):
        if r.element_id in self.rels:
            return
        if len(self.rels) >= self.max_rels:
            self.truncated = True
            return
        self.add_node(r.start_node)
        self.add_node(r.end_node)
        if r.start_node.element_id in self.nodes and r.end_node.element_id in self.nodes:
            self.rels[r.element_id] = _rel_dict(r)

    def walk(self, v):
        lib = _lib()
        if isinstance(v, lib.graph.Node):
            self.add_node(v)
        elif isinstance(v, lib.graph.Relationship):
            self.add_rel(v)
        elif isinstance(v, lib.graph.Path):
            for r in v.relationships:
                self.add_rel(r)
            for n in v.nodes:
                self.add_node(n)
        elif isinstance(v, (list, tuple)):
            for x in v:
                self.walk(x)
        elif isinstance(v, dict):
            for x in v.values():
                self.walk(x)

    def payload(self) -> dict:
        return {"nodes": list(self.nodes.values()), "rels": list(self.rels.values()), "truncated": self.truncated}


def _cell(v):
    """One table cell: scalars as they are, graph objects and containers as compact JSON text."""
    lib = _lib()
    if isinstance(v, lib.graph.Node):
        return json.dumps(_node_dict(v), default=str, ensure_ascii=False)
    if isinstance(v, lib.graph.Relationship):
        return json.dumps(_rel_dict(v), default=str, ensure_ascii=False)
    if isinstance(v, lib.graph.Path):
        return json.dumps({"nodes": [_node_dict(n) for n in v.nodes], "rels": [_rel_dict(r) for r in v.relationships]},
                          default=str, ensure_ascii=False)
    if isinstance(v, (list, tuple, dict)):
        return json.dumps(_to_json(v), default=str, ensure_ascii=False)
    return _plain(v)


def _to_json(v):
    lib = _lib()
    if isinstance(v, lib.graph.Node):
        return _node_dict(v)
    if isinstance(v, lib.graph.Relationship):
        return _rel_dict(v)
    if isinstance(v, lib.graph.Path):
        return {"nodes": [_node_dict(n) for n in v.nodes], "rels": [_rel_dict(r) for r in v.relationships]}
    if isinstance(v, (list, tuple)):
        return [_to_json(x) for x in v[:200]]
    if isinstance(v, dict):
        return {str(k): _to_json(x) for k, x in v.items()}
    return _plain(v)


# ---- running -----------------------------------------------------------------------
def run(cfg: dict, cypher: str, max_rows: int, timeout_s: int, params: dict | None = None,
        max_nodes: int = MAX_GRAPH_NODES) -> dict:
    """Run an ALREADY-GUARDED statement in a read transaction.
    -> {"names": [...], "rows": [[cell,...]], "graph": {nodes, rels, truncated}, "truncated": bool, "ms": int}"""
    lib = _lib()
    t0 = time.time()
    graph = _Graph(max_nodes=max_nodes)

    @lib.unit_of_work(timeout=timeout_s)
    def work(tx):
        res = tx.run(cypher, params or {})
        names = list(res.keys())
        rows, truncated = [], False
        for rec in res:
            if len(rows) >= max_rows:
                truncated = True
                break
            vals = list(rec.values())
            for v in vals:
                graph.walk(v)
            rows.append([_cell(v) for v in vals])
        return names, rows, truncated

    try:
        with _session(cfg) as s:
            names, rows, truncated = s.execute_read(work)
    except Neo4jError:
        raise
    except Exception as e:
        raise Neo4jError(clean_error(e))
    return {"names": names, "rows": rows, "graph": graph.payload(), "truncated": truncated,
            "ms": int((time.time() - t0) * 1000)}


def _read(cfg, statement: str, params: dict | None, timeout_s: int = 30) -> list:
    """Fixed server-side statements only (never user text)."""
    lib = _lib()

    @lib.unit_of_work(timeout=timeout_s)
    def work(tx):
        return [r for r in tx.run(statement, params or {})]

    try:
        with _session(cfg) as s:
            return s.execute_read(work)
    except Exception as e:
        raise Neo4jError(clean_error(e))


def _ids(ids) -> list[str]:
    out = [str(i) for i in (ids or []) if isinstance(i, (str, int)) and 0 < len(str(i)) <= 200]
    return out[:50]


def neighbours(cfg: dict, ids, limit: int = 50, rel_types=None, timeout_s: int = 30) -> dict:
    """The nodes next to the given nodes (expand). Fixed query; ids and limit are parameters."""
    ids = _ids(ids)
    if not ids:
        return {"nodes": [], "rels": [], "truncated": False}
    limit = max(1, min(int(limit), 200))
    types = [t for t in (rel_types or []) if isinstance(t, str)][:50] or None
    g = _Graph(max_nodes=limit * 2 + len(ids), max_rels=limit)
    rows = _read(cfg,
                 "MATCH (n)-[r]-(m) WHERE elementId(n) IN $ids AND ($types IS NULL OR type(r) IN $types) "
                 "RETURN n, r, m LIMIT $lim",
                 {"ids": ids, "types": types, "lim": limit + 1}, timeout_s)
    if len(rows) > limit:
        g.truncated = True
        rows = rows[:limit]
    for rec in rows:
        for v in rec.values():
            g.walk(v)
    return g.payload()


def between(cfg: dict, ids, timeout_s: int = 30) -> dict:
    """The relationships that join the given nodes to each other."""
    ids = _ids(ids)
    if len(ids) < 2:
        return {"nodes": [], "rels": [], "truncated": False}
    g = _Graph(max_nodes=len(ids) + 5, max_rels=MAX_GRAPH_RELS)
    for rec in _read(cfg, "MATCH (a)-[r]->(b) WHERE elementId(a) IN $ids AND elementId(b) IN $ids RETURN a, r, b LIMIT 500",
                     {"ids": ids}, timeout_s):
        for v in rec.values():
            g.walk(v)
    return g.payload()


def details(cfg: dict, ids, timeout_s: int = 30) -> dict:
    """All properties of the given nodes plus how many relationships of each type they have."""
    ids = _ids(ids)
    if not ids:
        return {"nodes": []}
    rows = _read(cfg,
                 "MATCH (n) WHERE elementId(n) IN $ids "
                 "OPTIONAL MATCH (n)-[r]-() "
                 "WITH n, type(r) AS t, "
                 "sum(CASE WHEN r IS NOT NULL AND startNode(r) = n THEN 1 ELSE 0 END) AS out, "
                 "sum(CASE WHEN r IS NOT NULL AND endNode(r) = n THEN 1 ELSE 0 END) AS inc "
                 "RETURN n, t, out, inc",
                 {"ids": ids}, timeout_s)
    nodes: dict = {}
    for n, t, out, inc in (r.values() for r in rows):
        d = nodes.setdefault(n.element_id, {**_node_dict(n), "degree": []})
        if t:
            d["degree"].append({"type": t, "out": out, "in": inc})
    return {"nodes": list(nodes.values())}


# ---- schema ------------------------------------------------------------------------
def introspect(cfg: dict, timeout_s: int = 60) -> dict:
    """Labels (with property names/types and node counts) and relationship types (with properties,
    and which labels they join). Counts and shapes only - no property values."""
    node_props: dict = {}
    for r in _read(cfg, "CALL db.schema.nodeTypeProperties()", None, timeout_s):
        for lab in (r["nodeLabels"] or []):
            node_props.setdefault(lab, {})
            if r["propertyName"]:
                node_props[lab][r["propertyName"]] = (r["propertyTypes"] or ["String"])[0]
    rel_props: dict = {}
    for r in _read(cfg, "CALL db.schema.relTypeProperties()", None, timeout_s):
        t = (r["relType"] or "").strip(":`")
        rel_props.setdefault(t, {})
        if r["propertyName"]:
            rel_props[t][r["propertyName"]] = (r["propertyTypes"] or ["String"])[0]
    ends: dict = {}
    try:
        viz = _read(cfg, "CALL db.schema.visualization()", None, timeout_s)
        if viz:
            nodes = {n.element_id: (n.get("name") or (sorted(n.labels) or ["?"])[0]) for n in viz[0]["nodes"]}
            for rel in viz[0]["relationships"]:
                ends.setdefault(rel.type, []).append(
                    {"from": nodes.get(rel.start_node.element_id, "?"), "to": nodes.get(rel.end_node.element_id, "?")})
    except Neo4jError:
        pass
    labels = []
    for lab, props in sorted(node_props.items()):
        try:
            cnt = _read(cfg, f"MATCH (n:`{lab.replace('`', '``')}`) RETURN count(n) AS c", None, timeout_s)[0]["c"]
        except Neo4jError:
            cnt = None
        labels.append({"label": lab, "count": cnt, "properties": [{"name": k, "type": v} for k, v in sorted(props.items())]})
    rels = []
    for t, props in sorted(rel_props.items()):
        try:
            cnt = _read(cfg, f"MATCH ()-[r:`{t.replace('`', '``')}`]->() RETURN count(r) AS c", None, timeout_s)[0]["c"]
        except Neo4jError:
            cnt = None
        rels.append({"type": t, "count": cnt, "joins": ends.get(t, []),
                     "properties": [{"name": k, "type": v} for k, v in sorted(props.items())]})
    return {"labels": labels, "relationship_types": rels}


def test(cfg: dict) -> str:
    rows = _read(cfg, "RETURN 1 AS ok", None, 15)
    if not rows:
        raise Neo4jError("The server did not answer.")
    return "Connection successful."


def write_access(cfg: dict) -> dict:
    """Could this account change data? Neo4j Enterprise has roles; Community and Desktop may not.
    AskData always uses read transactions and its own guard either way."""
    try:
        rows = _read(cfg, "SHOW CURRENT USER", None, 15)
    except Neo4jError:
        return {"can_write": None,
                "detail": "This Neo4j edition does not report the account's roles. AskData still reads in read-only "
                          "transactions and refuses any query that could change data."}
    roles = sorted({r for row in rows for r in (row.get("roles") or [])})
    if not roles:
        return {"can_write": None, "detail": "The account's roles could not be read. AskData still reads in read-only transactions."}
    risky = [r for r in roles if r.lower() in ("admin", "architect", "publisher", "editor")]
    if risky:
        return {"can_write": True, "detail": "This account has the role(s) " + ", ".join(risky) + ", which can change the graph. "
                "AskData only sends read-only queries, but a user with the 'reader' role is the strongest guarantee."}
    return {"can_write": False, "detail": "The account's role(s): " + ", ".join(roles) + "."}
