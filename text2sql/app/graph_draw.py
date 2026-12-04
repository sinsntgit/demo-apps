"""A Neo4j answer's graph as a picture (PNG) for the report PDF, the PowerPoint deck and scheduled emails.
Standalone: only numpy and matplotlib. The browser draws the same graph with Cytoscape (static/js/kgview.js); this is the
server-side equivalent, in the same colours (one per node type, in order of first appearance), dark text on white.

The graph is the capped payload of neo4j_conn.run: {"nodes": [{id, labels, props}], "rels": [{id, type, start, end, props}], "truncated"}."""
import io

PALETTE = ["#2a78d6", "#1a7f4b", "#c0561a", "#7a4fd0", "#b0397f", "#0f8b8d", "#9a6400", "#5c6b7a", "#c4352f", "#3f8f3f"]
NAME_KEYS = ("name", "title", "label", "id", "code", "description")
MAX_NODES = 300
LAYOUTS = ("force", "rings", "tree", "circle", "grid")


def name_of(n: dict) -> str:
    p = n.get("props") or {}
    for k in NAME_KEYS:
        if p.get(k) not in (None, "") and not isinstance(p[k], (dict, list)):
            return str(p[k])
    first = next((v for v in p.values() if isinstance(v, str) and v), None)
    return first or ((n.get("labels") or ["node"])[0])


def kinds(graph: dict) -> list[str]:
    """The node types in order of first appearance - the order that decides each one's colour."""
    seen: list[str] = []
    for n in graph.get("nodes") or []:
        k = (n.get("labels") or ["Node"])[0]
        if k not in seen:
            seen.append(k)
    return seen


def colour_of(graph: dict) -> dict:
    return {k: PALETTE[i % len(PALETTE)] for i, k in enumerate(kinds(graph))}


def positions(graph: dict, layout: str = "force") -> dict:
    """{node id: (x, y)} in a unit square-ish space. Deterministic: the same graph always gives the same picture."""
    import numpy as np
    nodes = (graph.get("nodes") or [])[:MAX_NODES]
    ids = [n["id"] for n in nodes]
    n = len(ids)
    if n == 0:
        return {}
    if n == 1:
        return {ids[0]: (0.0, 0.0)}
    index = {i: k for k, i in enumerate(ids)}
    edges = [(index[r["start"]], index[r["end"]]) for r in graph.get("rels") or [] if r["start"] in index and r["end"] in index and r["start"] != r["end"]]
    if layout == "circle" or (layout == "force" and not edges and n <= 12):
        a = np.linspace(0, 2 * np.pi, n, endpoint=False)
        return {i: (float(np.cos(t)), float(np.sin(t))) for i, t in zip(ids, a)}
    if layout == "grid" or (layout == "force" and not edges):
        cols = int(np.ceil(np.sqrt(n * 1.6)))
        return {i: (float(k % cols), float(-(k // cols))) for k, i in enumerate(ids)}
    deg = np.zeros(n)
    for a_, b_ in edges:
        deg[a_] += 1
        deg[b_] += 1
    if layout in ("rings", "tree"):
        # breadth-first from the most connected node of each component
        adj = [[] for _ in range(n)]
        for a_, b_ in edges:
            adj[a_].append(b_)
            adj[b_].append(a_)
        level = [-1] * n
        order = sorted(range(n), key=lambda k: (-deg[k], k))
        comps = []
        for root in order:
            if level[root] >= 0:
                continue
            level[root], queue, comp = 0, [root], [root]
            while queue:
                cur = queue.pop(0)
                for nb in adj[cur]:
                    if level[nb] < 0:
                        level[nb] = level[cur] + 1
                        queue.append(nb)
                        comp.append(nb)
            comps.append(comp)
        out, shift = {}, 0.0
        for comp in comps:
            by = {}
            for k in comp:
                by.setdefault(level[k], []).append(k)
            width = max(len(v) for v in by.values())
            for lv, members in by.items():
                for j, k in enumerate(members):
                    if layout == "tree":
                        out[ids[k]] = (shift + (j - (len(members) - 1) / 2), -float(lv) * 1.4)
                    else:
                        t = 2 * np.pi * j / len(members) + lv * 0.4
                        out[ids[k]] = (shift + lv * np.cos(t), lv * np.sin(t))
            shift += max(width, 2 * max(by)) + 1.5
        return out
    # force: Fruchterman-Reingold with a fixed seed
    rng = np.random.default_rng(7)
    pos = rng.random((n, 2)) * 2 - 1
    k_ = 1.0 / np.sqrt(n)
    temp = 0.2
    for _ in range(220):
        d = pos[:, None, :] - pos[None, :, :]
        dist = np.maximum(np.linalg.norm(d, axis=2), 1e-3)
        force = (d / dist[..., None]) * (k_ * k_ / dist)[..., None]
        disp = force.sum(axis=1)
        for a_, b_ in edges:
            delta = pos[a_] - pos[b_]
            dd = max(float(np.linalg.norm(delta)), 1e-3)
            f = delta / dd * (dd * dd / k_)
            disp[a_] -= f
            disp[b_] += f
        disp -= pos * 1.2 * k_ * np.sqrt(n)
        length = np.maximum(np.linalg.norm(disp, axis=1), 1e-9)
        pos += disp / length[:, None] * np.minimum(length, temp)[:, None]
        temp = max(0.002, temp * 0.97)
    return {i: (float(pos[k, 0]), float(pos[k, 1])) for k, i in enumerate(ids)}


def _short(s: str, n: int) -> str:
    s = str(s)
    return s if len(s) <= n else s[:n - 1] + "…"


def png(graph: dict, layout: str = "force", width_in: float = 7.0, height_in: float | None = None) -> bytes:
    """The picture. `width_in` is the printed width; the height follows the shape of the graph (between 3 and 6.5 inches)
    unless given. Relationship names are written on the lines while there are not too many of them."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyArrowPatch
    nodes = (graph.get("nodes") or [])[:MAX_NODES]
    pos = positions(graph, layout if layout in LAYOUTS else "force")
    cols = colour_of(graph)
    fig_h = height_in or 4.2
    fig, ax = plt.subplots(figsize=(width_in, fig_h), dpi=150)
    ax.axis("off")
    if not nodes:
        ax.text(0.5, 0.5, "No nodes", ha="center", va="center")
    else:
        xs = [p[0] for p in pos.values()]
        ys = [p[1] for p in pos.values()]
        spanx, spany = (max(xs) - min(xs)) or 1.0, (max(ys) - min(ys)) or 1.0
        if height_in is None:                                   # follow the shape, within sensible limits
            fig.set_size_inches(width_in, min(5.0, max(3.0, width_in * spany / spanx * 0.8 + 0.6)))
        padx, pady = spanx * 0.12 + 0.2, spany * 0.18 + 0.2
        ax.set_xlim(min(xs) - padx, max(xs) + padx)
        ax.set_ylim(min(ys) - pady, max(ys) + pady)
        many = len(nodes) > 40
        size = 90 if len(nodes) <= 20 else 55 if not many else 28
        fs = 7.5 if len(nodes) <= 20 else 6 if not many else 4.5
        labelled = len(graph.get("rels") or []) <= 45
        for r in graph.get("rels") or []:
            if r["start"] not in pos or r["end"] not in pos:
                continue
            (x1, y1), (x2, y2) = pos[r["start"]], pos[r["end"]]
            ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle="-|>", mutation_scale=7, color="#8a8982", lw=0.8,
                                         shrinkA=6, shrinkB=6, connectionstyle="arc3,rad=0.08", zorder=1))
            if labelled and x1 != x2 or labelled and y1 != y2:
                ax.text((x1 + x2) / 2, (y1 + y2) / 2, _short(r["type"], 18), fontsize=fs - 1, color="#16160f", ha="center", va="center", zorder=3,
                        bbox={"facecolor": "white", "edgecolor": "none", "pad": 0.6, "alpha": 0.85})
        for n in nodes:
            x, y = pos[n["id"]]
            ax.scatter([x], [y], s=size, color=cols[(n.get("labels") or ["Node"])[0]], zorder=2, linewidths=0)
            ax.annotate(_short(name_of(n), 22), (x, y), xytext=(0, -7), textcoords="offset points", ha="center", va="top", fontsize=fs, color="#16160f", zorder=4)
        handles = [plt.Line2D([0], [0], marker="o", color="none", markerfacecolor=c, markersize=5, label=k) for k, c in cols.items()]
        ax.legend(handles=handles, loc="lower left", fontsize=6.5, frameon=False, ncol=min(len(handles), 5), bbox_to_anchor=(0, -0.02))
    fig.subplots_adjust(0.01, 0.01, 0.99, 0.99)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def size(data: bytes) -> tuple[int, int]:
    """(width, height) in pixels of a PNG made here."""
    import struct
    return struct.unpack(">II", data[16:24])
