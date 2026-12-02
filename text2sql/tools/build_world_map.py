"""Builds static/vendor/world-countries.json - the country outlines the dashboard map draws (browser and PDF use the same file).

Source: Natural Earth 1:110m admin-0 countries (public domain), as packaged in the world-atlas npm package
(countries-110m.json, TopoJSON, ISC licence). ISO codes and names from pycountry. Run once when updating the map:

    npm pack world-atlas@2.0.2 && tar xzf world-atlas-2.0.2.tgz
    pip install pycountry
    python tools/build_world_map.py package/countries-110m.json

Output: {"source", "width", "height", "countries": [{"name", "a2", "a3", "keys": [lower-case names/codes it matches],
"rings": [[[x, y], ...], ...]}]}, in an equirectangular projection (x = longitude + 180, y = 90 - latitude), Antarctica left out.
"""
import json
import sys
from pathlib import Path

import pycountry

ALIASES = {   # common ways a country is written in business data
    "US": ["usa", "u.s.", "u.s.a.", "america", "united states of america", "us of america"],
    "GB": ["uk", "u.k.", "great britain", "britain", "england", "scotland", "wales", "northern ireland"],
    "RU": ["russia"], "KR": ["south korea", "korea", "republic of korea"], "KP": ["north korea"],
    "VN": ["vietnam"], "CZ": ["czech republic", "czechia"], "IR": ["iran"], "SY": ["syria"], "LA": ["laos"],
    "BO": ["bolivia"], "VE": ["venezuela"], "TZ": ["tanzania"], "MD": ["moldova"], "TW": ["taiwan"],
    "AE": ["uae", "u.a.e.", "emirates"], "NL": ["holland", "the netherlands"], "CI": ["ivory coast", "cote d'ivoire"],
    "CD": ["dr congo", "drc", "democratic republic of the congo", "congo (kinshasa)"], "CG": ["congo", "congo (brazzaville)"],
    "MK": ["macedonia"], "SZ": ["swaziland"], "TR": ["turkey", "turkiye"], "BN": ["brunei"], "PS": ["palestine"],
}


def decode(topo):
    sx, sy = topo["transform"]["scale"]
    tx, ty = topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        pts = []
        for dx, dy in arc:
            x += dx
            y += dy
            pts.append((x * sx + tx, y * sy + ty))
        arcs.append(pts)

    def ring(idx):
        out = []
        for i in idx:
            pts = arcs[i] if i >= 0 else list(reversed(arcs[~i]))
            out.extend(pts if not out else pts[1:])
        return out
    return ring


def unwrap(pts):
    """A ring that crosses the date line jumps ~360 between two points and would streak across the map: keep it continuous
    (some x below 0 or above 360) - main() then adds a copy shifted by 360 so both halves show and the frame clips the rest."""
    out = [pts[0]]
    for x, y in pts[1:]:
        px = out[-1][0]
        while x - px > 180:
            x -= 360
        while px - x > 180:
            x += 360
        out.append((round(x, 2), y))
    return out


def main(path):
    topo = json.loads(Path(path).read_text())
    ring = decode(topo)
    out = []
    for g in topo["objects"]["countries"]["geometries"]:
        name = g["properties"]["name"]
        if name == "Antarctica" or not g.get("arcs"):
            continue
        c = pycountry.countries.get(numeric=str(g.get("id", "")).zfill(3)) if g.get("id") else None
        if c is None:
            c = next((x for x in pycountry.countries if name.lower() in (x.name.lower(), getattr(x, "common_name", "").lower())), None)
        if c is None and name == "Kosovo":
            a2, a3, names = "XK", "XKX", ["kosovo"]
        elif c is None:
            a2, a3, names = "", "", []
        else:
            a2, a3 = c.alpha_2, c.alpha_3
            names = [c.name, getattr(c, "common_name", ""), getattr(c, "official_name", "")]
        polys = g["arcs"] if g["type"] == "MultiPolygon" else [g["arcs"]]
        rings = []
        for poly in polys:
            for r in poly:
                pts = unwrap([(round(lon + 180, 2), round(90 - lat, 2)) for lon, lat in ring(r)])
                if len(pts) >= 3:
                    rings.append(pts)
                    xs = [x for x, _ in pts]
                    if min(xs) < 0 or max(xs) > 360:
                        shift = 360 if min(xs) < 0 else -360
                        rings.append([(round(x + shift, 2), y) for x, y in pts])
        keys = {k.lower() for k in [name, a2, a3, *names, *ALIASES.get(a2, [])] if k}
        out.append({"name": name, "a2": a2, "a3": a3, "keys": sorted(keys), "rings": rings})
    doc = {"source": "Natural Earth 1:110m countries (public domain), via world-atlas 2.0.2 (ISC). Built by tools/build_world_map.py.",
           "width": 360, "height": 150, "countries": sorted(out, key=lambda c: c["name"])}
    dest = Path(__file__).parent.parent / "static" / "vendor" / "world-countries.json"
    dest.write_text(json.dumps(doc, separators=(",", ":")))
    print(dest, len(out), "countries", dest.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main(sys.argv[1])
