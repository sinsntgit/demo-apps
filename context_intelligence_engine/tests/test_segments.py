"""Five k-means customer clusters + their evidence cards + the drill-through API (needs the built database)."""
import json, pytest
from cie import db, api_exec as E, segments as S
from cie.config import DB_PATH

pytestmark = pytest.mark.skipif(not DB_PATH.exists(), reason="database not built")


def con():
    return db.connect(readonly=True)


def test_five_clusters_cover_every_session():
    c = con()
    n = c.execute("SELECT COUNT(*) FROM conversation_session").fetchone()[0]
    m = c.execute("SELECT COUNT(DISTINCT session_id), COUNT(*) FROM session_cluster_membership WHERE family='segment'").fetchone()
    assert m[0] == m[1] == n
    keys = {json.loads(r[0])["archetype"] for r in c.execute("SELECT profile FROM cluster_master WHERE family='segment'")}
    assert keys == set(S.KEYS)


def test_each_cluster_has_score_and_card():
    c = con()
    d = E.segments(c, {})
    assert d["k"] == 5
    for s in d["segments"]:
        assert 0 <= s["priority"] <= 1 and set(s["scores"]) == set(d["weights"])
        assert s["card"] and s["card"]["ci_lo"] <= s["card"]["rate"] <= s["card"]["ci_hi"]


def test_drill_through_returns_contributing_sessions():
    c = con()
    cid = E.segments(c, {})["segments"][0]["cluster_id"]
    r = E.sessions(c, {"cluster": [str(cid)], "limit": ["5"]})
    assert r["total"] > 0 and len(r["rows"]) == 5
    card = E.segments(c, {})["segments"][0]["card"]["card_id"]
    assert E.sessions(c, {"card": [str(card)]})["total"] == r["total"]
    sid = r["rows"][0]["session_id"]
    assert E.trace_block(c, sid)


def test_multi_intent_filter():
    c = con()
    r = E.sessions(c, {"multi": ["1"], "limit": ["3"]})
    assert r["total"] > 0 and all(len(x["intent_names"]) >= 2 for x in r["rows"])


def test_export_html_is_self_contained(tmp_path):
    from cie import export_html
    out, n, size = export_html.export(tmp_path / "x.html", per_cluster=8, per_intent=2, per_card=3, multi=5)
    h = out.read_text(encoding="utf-8")
    assert "window.__DATA__=" in h and n > 36
    assert "src=\"http" not in h and "href=\"http" not in h             # nothing loaded from outside: the file works when shared
    assert h.count("</script>") == h.count("<script")                  # embedded text cannot close the script tag
