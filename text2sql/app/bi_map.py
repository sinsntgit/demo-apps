"""Country map cards on dashboards ("map_chart"): which country each row means, the value per country, and the PDF picture.

The outlines are static/vendor/world-countries.json (Natural Earth 1:110m, built by tools/build_world_map.py); the browser draws
the same file (static/js/bireport.js::mapChart), so both match a row to a country the same way: by ISO code (DE, DEU), English
name or a common alias ("USA", "UK"), ignoring case and surrounding spaces. Rows for the same country are added up when the
figure can be added (amounts, counts) and averaged otherwise (rates, prices) - the chart rules of the rest of the product."""
import io
import json
import re
from functools import lru_cache
from pathlib import Path

FILE = Path(__file__).parent.parent / "static" / "vendor" / "world-countries.json"
COUNTRY_WORDS = re.compile(r"(^|_| )(country|countries|country_code|country_name|land|land1|nation)($|_| )", re.I)


@lru_cache(maxsize=1)
def world() -> dict:
    doc = json.loads(FILE.read_text(encoding="utf-8"))
    index = {}
    for i, c in enumerate(doc["countries"]):
        for k in c["keys"]:
            index.setdefault(k, i)
    doc["index"] = index
    return doc


def country_of(value) -> dict | None:
    if value is None or isinstance(value, bool):
        return None
    w = world()
    i = w["index"].get(str(value).strip().lower())
    return None if i is None else w["countries"][i]


def looks_like_country(name: str) -> bool:
    return bool(COUNTRY_WORDS.search(name or ""))


def values(d: dict, meta: list[dict], rows: list[list]) -> dict:
    """{"countries": {country name: value}, "raw": {country name: the value as in the data}, "unmatched": [values not on the
    map], "min", "max"} for a map_chart's data {country_column, value_column}."""
    names = [m["name"] for m in meta]
    ci, vi = names.index(d["country_column"]), names.index(d["value_column"])
    additive = meta[vi].get("additive")
    sums, counts, raw, unmatched = {}, {}, {}, []
    for r in rows:
        v = r[vi]
        if v is None or isinstance(v, bool) or not isinstance(v, (int, float)):
            continue
        c = country_of(r[ci])
        if c is None:
            if r[ci] is not None and str(r[ci]) not in unmatched:
                unmatched.append(str(r[ci]))
            continue
        sums[c["name"]] = sums.get(c["name"], 0) + v
        counts[c["name"]] = counts.get(c["name"], 0) + 1
        raw.setdefault(c["name"], r[ci])
    vals = {k: round(s if additive else s / counts[k], 6) for k, s in sums.items()}
    return {"countries": vals, "raw": raw, "unmatched": unmatched[:20],
            "min": min(vals.values()) if vals else None, "max": max(vals.values()) if vals else None}


SHADES = 5


def shade(v, lo, hi) -> int:
    """0 .. SHADES-1: the colour step of a value (the browser uses the same steps)."""
    if v is None or lo is None or hi is None or hi == lo:
        return SHADES - 1
    return min(SHADES - 1, int((v - lo) / (hi - lo) * SHADES))


def png(vals: dict, accent: str = "#1f6fb2", width_in: float = 7.0) -> bytes:
    """The map as a PNG for the PDF and the PowerPoint deck: countries without a figure in light grey, the others in five
    steps of the accent colour, with a small legend of the lowest and highest value."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import to_rgb
    w = world()
    base = to_rgb(accent)
    steps = [tuple(1 - (1 - ch) * (0.25 + 0.75 * i / (SHADES - 1)) for ch in base) for i in range(SHADES)]
    polys, colours = [], []
    for c in w["countries"]:
        v = vals["countries"].get(c["name"])
        col = (0.9, 0.9, 0.9) if v is None else steps[shade(v, vals["min"], vals["max"])]
        for r in c["rings"]:
            polys.append(r)
            colours.append(col)
    fig, ax = plt.subplots(figsize=(width_in, width_in * w["height"] / w["width"]), dpi=150)
    ax.add_collection(PolyCollection(polys, facecolors=colours, edgecolors="white", linewidths=0.3))
    ax.set_xlim(0, w["width"])
    ax.set_ylim(w["height"], 0)
    ax.set_aspect("equal")
    ax.axis("off")
    fig.subplots_adjust(0, 0, 1, 1)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor="white")
    plt.close(fig)
    return buf.getvalue()
