"""Export the finished analysis as ONE self-contained HTML file (the executive page with all data embedded).

  python -m cie.export_html                      # -> reports/executive_overview.html
  python -m cie.export_html --out x.html --per-cluster 150 --per-intent 20

Everything computed on the full database (cluster sizes, scores, intent table, evidence cards, validation, glossary) is embedded as is.
Sessions and traces cannot all be embedded (100K sessions x ~7 traces), so the file carries a representative, seeded sample for the
drill-through: every real-sample session, the closest and a random slice of each cluster, the sessions behind every evidence card,
a slice of every intent and of multi-intent sessions. The page states this wherever it matters. No server or internet is needed.
"""
import argparse, datetime as dt, json, random
from pathlib import Path
from . import db, glossary, api_exec as E, api_insights as X
from .config import UI_DIR, REPORTS, DB_PATH
from .server import session_detail, q

KEEP_TURN = ("seq", "turn_no", "trace_id", "kind", "event_type", "event_value", "user_text", "agent_text", "agent_role")


def _slim(d):
    """Keep only what the page renders (smaller file)."""
    s = d["session"]
    return {"session": {k: s.get(k) for k in ("session_id", "source", "created_at", "n_traces", "n_turns", "n_user_utterances", "auth_state", "city", "state", "outcome")},
            "turns": [{**{k: t.get(k) for k in KEEP_TURN},
                       "signals": [{k: x[k] for k in ("type", "category", "method", "confidence")} for x in t["signals"]],
                       "tools": [{"tool": x["tool"], "failed": x["failed"]} for x in t["tools"]]} for t in d["turns"]],
            "episodes": [{k: e.get(k) for k in ("ep_no", "kind", "start_seq", "end_seq", "intent_id", "intent_name", "intent_conf", "boundary_reason", "friction", "text")} for e in d["episodes"]],
            "intents": [{k: i.get(k) for k in ("intent_id", "role", "confidence", "name")} for i in d["intents"]],
            "traces": [{**{k: t.get(k) for k in ("trace_id", "turn_no", "created_at", "status_code", "n_spans")}, "spans": t["spans"][:25]} for t in d["traces"]],
            "segment": d["segment"], "thread": [{k: x.get(k) for k in ("session_id", "created_at", "intent_id", "outcome")} for x in (d.get("thread") or [])][:8],
            "raw": ({"landing_file": d["raw"]["landing_file"], "line_no": d["raw"]["line_no"], "sha256": d["raw"]["sha256"]} if d.get("raw") else None)}


def _row(d, names):
    s = d["session"]
    goals = []
    for e in d["episodes"]:
        if e["kind"] == "goal" and e["intent_id"] and e["intent_id"] != "UNKNOWN" and e["intent_id"] not in goals:
            goals.append(e["intent_id"])
    first = next((t["user_text"] for t in d["turns"] if t["user_text"] and len(t["user_text"]) > 12), None)
    seg = d["segment"]
    return {"session_id": s["session_id"], "source": s["source"], "created_at": s["created_at"], "n_traces": s["n_traces"], "n_turns": s["n_turns"],
            "outcome": s["outcome"], "city": s["city"], "state": s["state"], "intent_names": [names.get(i, i) for i in goals],
            "segment": seg["label"] if seg else None, "segment_id": seg["cluster_id"] if seg else None, "first_words": first}


def build(db_path=None, per_cluster=80, per_intent=10, per_card=25, multi=100, seed=7):
    con = db.connect(db_path, readonly=True)
    rng = random.Random(seed)
    names = {r[0]: r[1] for r in con.execute("SELECT intent_id, name FROM dim_intent")}
    seg = E.segments(con, {})
    intents = E.intents(con, {})
    cards = X.cards_list(con, {})["cards"]
    order, cluster_sess, card_sess = [], {}, {}
    seen = set()

    def add(ids):
        out = []
        for i in ids:
            if i not in seen:
                seen.add(i); order.append(i)
            out.append(i)
        return out

    add([r[0] for r in con.execute("SELECT session_id FROM conversation_session WHERE source='verizon_sample' ORDER BY created_at")])
    for s in seg["segments"]:
        cid = s["cluster_id"]
        top = [r[0] for r in con.execute("SELECT session_id FROM session_cluster_membership WHERE cluster_id=? ORDER BY similarity DESC LIMIT ?", (cid, per_cluster // 2))]
        pool = [r[0] for r in con.execute("SELECT session_id FROM session_cluster_membership WHERE cluster_id=? ORDER BY session_id LIMIT 4000", (cid,))]
        topset = set(top); cand = [p for p in pool if p not in topset]
        rest = rng.sample(cand, min(per_cluster - len(top), len(cand)))
        cluster_sess[str(cid)] = add(top + rest)
    card_ids = {}
    for c in cards:
        cid = c["card_id"]
        quote = [r[0] for r in con.execute("SELECT DISTINCT session_id FROM evidence_ref WHERE card_id=?", (cid,))]
        ids = quote + [r["session_id"] for r in E.sessions(con, {"card": [str(cid)], "limit": [str(per_card)]})["rows"]]
        card_sess[str(cid)] = add(list(dict.fromkeys(ids)))
    for it in intents["intents"]:
        ids = [r[0] for r in con.execute("SELECT session_id FROM session_intent WHERE role='primary' AND intent_id LIKE ? LIMIT 600", (it["intent"] + "%",))]
        add(rng.sample(ids, min(per_intent, len(ids))))
    mids = [r[0] for r in con.execute("SELECT session_id FROM session_episode WHERE kind='goal' AND intent_id IS NOT NULL AND intent_id!='UNKNOWN' GROUP BY session_id HAVING COUNT(DISTINCT intent_id)>=2 LIMIT 3000")]
    add(rng.sample(mids, min(multi, len(mids))))
    sess, rows = {}, {}
    for sid in order:
        d = session_detail(con, sid)
        if d:
            sess[sid] = _slim(d)
            rows[sid] = _row(sess[sid], names)
    order = [i for i in order if i in rows]
    # real sample first, then the rest by time
    order.sort(key=lambda i: (rows[i]["source"] != "verizon_sample", str(rows[i]["created_at"])))
    cardd = {str(c["card_id"]): X.card_detail(con, c["card_id"]) for c in cards}
    for v in cardd.values():
        v.pop("versions", None); v.pop("pattern", None)
    src = {r[0]: r[1] for r in con.execute("SELECT source, COUNT(*) FROM conversation_session GROUP BY 1")}
    val = json.load(open(REPORTS / "validation.json", encoding="utf-8")) if (REPORTS / "validation.json").exists() else {"gates": {}, "statement": "Validation has not been run."}
    last = con.execute("SELECT MAX(finished_at) FROM processing_run WHERE status='ok'").fetchone()[0]
    return {"meta": {"built": dt.datetime.now().strftime("%Y-%m-%d %H:%M"), "last_run": last,
                     "sources": " and ".join(f"{n:,} {'real' if k == 'verizon_sample' else k}" for k, n in sorted(src.items(), reverse=True)) + " sessions."},
            "segments": seg, "intents": intents, "cards": cards, "card": cardd, "glossary": glossary.payload(), "validation": val,
            "order": order, "rows": rows, "sess": sess, "clusterSess": cluster_sess, "cardSess": card_sess}


def export(out=None, **kw):
    out = Path(out or REPORTS / "executive_overview.html")
    data = build(**kw)
    html = (UI_DIR / "index.html").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str).replace("</", "<\\/")      # '</script>' safe
    assert "<script>\n/* All trace text" in html
    html = html.replace("<script>\n/* All trace text", f"<script>window.__DATA__={blob};</script>\n<script>\n/* All trace text", 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return out, len(data["sess"]), out.stat().st_size


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out"); ap.add_argument("--db", default=str(DB_PATH))
    ap.add_argument("--per-cluster", type=int, default=80); ap.add_argument("--per-intent", type=int, default=10)
    ap.add_argument("--per-card", type=int, default=30); ap.add_argument("--multi", type=int, default=120)
    a = ap.parse_args(argv)
    out, n, size = export(a.out, db_path=a.db, per_cluster=a.per_cluster, per_intent=a.per_intent, per_card=a.per_card, multi=a.multi)
    print(f"wrote {out}  ({n:,} sessions embedded, {size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
