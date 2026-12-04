"""A Neo4j node / relationship / path that sits in a result cell (JSON text, see neo4j_conn) as one readable line.
Standalone. Mirrors static/js/results.js `graphText` - keep the two the same."""
import json

NAME_KEYS = ("name", "title", "label", "id")


def is_graph_cell(v) -> bool:
    return isinstance(v, str) and v[:1] == "{" and (v.startswith('{"id"') or v.startswith('{"nodes"'))


def cell(v):
    """The readable text of a graph cell, or None when `v` is not one."""
    if not is_graph_cell(v):
        return None
    try:
        o = json.loads(v)
    except ValueError:
        return None
    if not isinstance(o, dict):
        return None
    p = o.get("props") or {}
    if o.get("labels") is not None:
        name = next((p[k] for k in NAME_KEYS if p.get(k) is not None), "")
        return f"({':'.join(o['labels']) or 'node'}) {name}".strip()
    if o.get("type"):
        return f"[{o['type']}] " + ", ".join(f"{k}: {x}" for k, x in list(p.items())[:3])
    if o.get("nodes") is not None:
        return f"path: {len(o['nodes'])} nodes, {len(o.get('rels') or [])} relationships"
    return None


def text(v):
    """Any cell as text for a document: graph cells readable, everything else unchanged."""
    return cell(v) or v
