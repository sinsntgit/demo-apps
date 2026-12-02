"""Executive UI API: customer segments (k-means clusters), intents per session, drill-through to the sessions and traces behind
every number, and the trace list. Imported by server.py.  Every list endpoint accepts the same drill-through filters
(cluster, card, intent, multi, outcome, q) so any figure on any page can open the sessions that produced it."""
import json
from collections import Counter, defaultdict
from .config import SCORE_WEIGHTS, SCORING_VERSION, K_ANON


def q(con, sql, args=()):
    return [dict(r) for r in con.execute(sql, args).fetchall()]


def src(p, alias="s"):
    v = (p.get("source") or ["all"])[0]
    if v in ("verizon_sample", "fixtures", "synthetic"):
        return f" AND {alias}.source=? ", [v]
    return f" AND {alias}.source IN ('verizon_sample','synthetic','fixtures') ", []


def _names(con):
    return {r[0]: r[1] for r in con.execute("SELECT intent_id, name FROM dim_intent")}


def l2(intent_id):
    """BILL.EXPLAIN.CHARGES -> BILL.EXPLAIN (level-2 intent); level-1 ids and None pass through."""
    return ".".join((intent_id or "UNKNOWN").split(".")[:2])


# ------------------------------------------------------------------ overview / segments
def segments(con, p):
    f, a = src(p)
    names = _names(con)
    total = con.execute(f"SELECT COUNT(*) FROM conversation_session s WHERE 1=1 {f}", a).fetchone()[0] or 1
    rows = q(con, "SELECT * FROM cluster_master WHERE family='segment' ORDER BY stable_id")
    sizes = {r["cluster_id"]: r["n"] for r in q(con, f"""SELECT m.cluster_id, COUNT(*) n FROM session_cluster_membership m JOIN conversation_session s ON s.session_id=m.session_id
                                                          WHERE m.family='segment' {f} GROUP BY 1""", a)}
    cards = {r["pattern_key"]: r for r in q(con, "SELECT card_id, pattern_key, confidence, composite, metrics, title, status FROM evidence_card WHERE valid_to IS NULL AND kind='segment'")}
    out = []
    for r in rows:
        prof = json.loads(r["profile"] or "{}")
        card = cards.get(f"segment:{prof.get('archetype')}")
        met = json.loads(card["metrics"]) if card else None
        ints = [(i[0], i[1]) for i in json.loads(r["top_intents"] or "[]")]
        out.append({"cluster_id": r["cluster_id"], "key": prof.get("archetype"), "label": r["label"], "meaning": prof.get("meaning"),
                    "sessions": sizes.get(r["cluster_id"], 0), "share": sizes.get(r["cluster_id"], 0) / total, "stability": r["stability"], "silhouette": r["silhouette"],
                    "priority": prof.get("priority"), "scores": prof.get("scores"), "repeat_7d": prof.get("repeat_7d"), "published": r["published"],
                    "top_signals": [{"type": s[0], "share": s[1], "lift": s[2]} for s in json.loads(r["top_signals"] or "[]")],
                    "top_intents": [{"intent_id": i, "name": names.get(i, i), "sessions": n} for i, n in ints],
                    "esc_rate": r["esc_rate"], "abandon_rate": r["abandon_rate"], "status": r["status"],
                    "card": ({"card_id": card["card_id"], "confidence": card["confidence"], "title": card["title"], "metric": met["metric_label"], "rate": met["rate"],
                              "ci_lo": met["ci_lo"], "ci_hi": met["ci_hi"], "baseline": met["baseline"], "lift": met["lift"], "status": card["status"]} if card else None)})
    out.sort(key=lambda x: -(x["priority"] or 0))
    n_tr = con.execute("SELECT COUNT(*) FROM conversation_trace").fetchone()[0] if not a else con.execute(
        f"SELECT COUNT(*) FROM conversation_trace t JOIN conversation_session s ON s.session_id=t.session_id WHERE 1=1 {f}", a).fetchone()[0]
    multi = con.execute(f"""SELECT COUNT(*) FROM (SELECT e.session_id FROM session_episode e JOIN conversation_session s ON s.session_id=e.session_id
                           WHERE e.kind='goal' AND e.intent_id IS NOT NULL AND e.intent_id!='UNKNOWN' {f} GROUP BY e.session_id HAVING COUNT(DISTINCT e.intent_id)>=2)""", a).fetchone()[0]
    return {"sessions": total, "traces": n_tr, "multi_intent_sessions": multi, "segments": out, "weights": SCORE_WEIGHTS, "scoring_version": SCORING_VERSION,
            "k": len(out), "note": "Segments are k-means clusters over all sessions. Scores are computed on the whole book; counts follow the data selector."}


# ------------------------------------------------------------------ intents
def intents(con, p):
    f, a = src(p)
    names = _names(con)
    prim = {}
    for r in q(con, f"""SELECT si.intent_id, COUNT(*) n, SUM(s.outcome='escalated') esc, SUM(s.outcome='abandoned') abn, SUM(COALESCE(sf.n_auth_failures,0)>0) auth,
                        SUM(COALESCE(sf.opp_flag,0)) opp, SUM(EXISTS(SELECT 1 FROM conversation_session x WHERE x.previous_session_id=s.session_id)) rep
                        FROM session_intent si JOIN conversation_session s ON s.session_id=si.session_id LEFT JOIN session_feature sf ON sf.session_id=s.session_id
                        WHERE si.role='primary' {f} GROUP BY 1""", a):
        k = l2(r["intent_id"]); d = prim.setdefault(k, Counter())
        for c in ("n", "esc", "abn", "auth", "opp", "rep"):
            d[c] += r[c] or 0
    anyc = Counter()
    for r in q(con, f"""SELECT e.intent_id, COUNT(DISTINCT e.session_id) n FROM session_episode e JOIN conversation_session s ON s.session_id=e.session_id
                        WHERE e.kind='goal' AND e.intent_id IS NOT NULL {f} GROUP BY 1""", a):
        anyc[l2(r["intent_id"])] += r["n"]                      # approximate for L3 siblings in one session; exact at L3, summed at L2
    tot = sum(d["n"] for d in prim.values()) or 1
    book = {c: sum(d[c] for d in prim.values()) / tot for c in ("esc", "abn", "auth", "opp", "rep")}
    rows = []
    for k, d in prim.items():
        n = d["n"] or 1
        rows.append({"intent": k, "name": names.get(k, k), "domain": names.get(k.split(".")[0], k.split(".")[0]), "domain_id": k.split(".")[0],
                     "sessions": d["n"], "share": d["n"] / tot, "any_episode_sessions": anyc.get(k, 0),
                     "escalated": d["esc"] / n, "abandoned": d["abn"] / n, "auth_failure": d["auth"] / n, "opportunity": d["opp"] / n, "repeat": d["rep"] / n})
    rows.sort(key=lambda r: -r["sessions"])
    dom = defaultdict(lambda: {"sessions": 0, "intents": 0})
    for r in rows:
        dom[r["domain_id"]]["sessions"] += r["sessions"]; dom[r["domain_id"]]["intents"] += 1
    domains = sorted(({"domain_id": k, "name": names.get(k, k), **v, "share": v["sessions"] / tot} for k, v in dom.items()), key=lambda x: -x["sessions"])
    hist = {r["n"]: r["c"] for r in q(con, f"""SELECT n, COUNT(*) c FROM (SELECT e.session_id, COUNT(DISTINCT e.intent_id) n FROM session_episode e JOIN conversation_session s ON s.session_id=e.session_id
                                              WHERE e.kind='goal' AND e.intent_id IS NOT NULL AND e.intent_id!='UNKNOWN' {f} GROUP BY 1) GROUP BY 1""", a)}
    pairs = Counter()
    for r in q(con, f"""SELECT a.intent_id ia, b.intent_id ib FROM session_episode a JOIN session_episode b ON b.session_id=a.session_id AND b.ep_no>a.ep_no
                        JOIN conversation_session s ON s.session_id=a.session_id WHERE a.kind='goal' AND b.kind='goal' AND a.intent_id IS NOT NULL AND b.intent_id IS NOT NULL
                        AND a.intent_id!=b.intent_id AND a.intent_id!='UNKNOWN' AND b.intent_id!='UNKNOWN' {f}""", a):
        x, y = l2(r["ia"]), l2(r["ib"])
        if x != y:
            pairs[(x, y)] += 1
    return {"book": book, "intents": rows, "domains": domains, "intents_per_session": hist,
            "pairs": [{"from": x, "to": y, "from_name": names.get(x, x), "to_name": names.get(y, y), "sessions": n} for (x, y), n in pairs.most_common(10)],
            "note": "One row per level-2 intent. 'Sessions' counts each session once under its primary intent; 'any episode' counts sessions where the intent was raised at any point."}


# ------------------------------------------------------------------ sessions (drill-through)
def _card_filter(con, cid):
    """Return (sql, args, note) restricting s to the sessions that contributed to evidence card `cid`."""
    c = con.execute("SELECT pattern_key, pattern_id FROM evidence_card WHERE card_id=?", (cid,)).fetchone()
    if not c:
        return " AND 0 ", [], "card not found"
    if c["pattern_key"].startswith("segment:"):
        cl = con.execute("SELECT cluster_id FROM cluster_master WHERE family='segment' AND json_extract(profile,'$.archetype')=?", (c["pattern_key"].split(":", 1)[1],)).fetchone()
        return " AND s.session_id IN (SELECT session_id FROM session_cluster_membership WHERE cluster_id=? AND family='segment') ", [cl[0] if cl else -1], "sessions in this k-means cluster"
    from .cards import _cell_sessions
    pm = con.execute("SELECT * FROM pattern_master WHERE pattern_key=?", (c["pattern_key"],)).fetchone()   # pattern_id changes on every rebuild; the key is stable
    ids = [r[0] for r in _cell_sessions(con, dict(pm), limit=1000)] if pm else []
    return f" AND s.session_id IN ({','.join('?' * len(ids)) or 'NULL'}) ", ids, f"first {len(ids)} sessions of the pattern's cell (the card's evidence quotes come from these)"


def sessions(con, p):
    f, a = src(p)
    where, args, note = [], list(a), None
    g = lambda k: (p.get(k) or [None])[0]
    if g("cluster"):
        where.append("s.session_id IN (SELECT session_id FROM session_cluster_membership WHERE cluster_id=? AND family='segment')"); args.append(int(g("cluster")))
    if g("card"):
        sql, ar, note = _card_filter(con, int(g("card")))
        where.append(sql.replace(" AND ", "", 1).strip()); args += ar
    if g("intent"):
        where.append("EXISTS (SELECT 1 FROM session_episode e WHERE e.session_id=s.session_id AND e.kind='goal' AND e.intent_id LIKE ?)"); args.append(g("intent") + "%")
    if g("intent2"):                                   # sessions that raised BOTH intents (in any order)
        where.append("EXISTS (SELECT 1 FROM session_episode e WHERE e.session_id=s.session_id AND e.kind='goal' AND e.intent_id LIKE ?)"); args.append(g("intent2") + "%")
    if g("primary"):
        where.append("EXISTS (SELECT 1 FROM session_intent si WHERE si.session_id=s.session_id AND si.role='primary' AND si.intent_id LIKE ?)"); args.append(g("primary") + "%")
    if g("multi"):
        where.append("s.session_id IN (SELECT session_id FROM session_episode WHERE kind='goal' AND intent_id IS NOT NULL AND intent_id!='UNKNOWN' GROUP BY session_id HAVING COUNT(DISTINCT intent_id)>=2)")
    if g("outcome"):
        where.append("s.outcome=?"); args.append(g("outcome"))
    if g("signal"):
        where.append("EXISTS (SELECT 1 FROM session_signal x WHERE x.session_id=s.session_id AND x.type=?)"); args.append(g("signal"))
    if g("q"):
        where.append("(s.session_id LIKE ? OR s.external_id LIKE ? OR EXISTS (SELECT 1 FROM conversation_turn t WHERE t.session_id=s.session_id AND t.user_text LIKE ?))")
        args += [f"%{g('q')}%"] * 3
    w = (" AND " + " AND ".join(where)) if where else ""
    limit = min(int(g("limit") or 50), 200); offset = int(g("offset") or 0)
    base = f"FROM conversation_session s WHERE 1=1 {f} {w}"
    total = con.execute(f"SELECT COUNT(*) {base}", args).fetchone()[0]
    rows = q(con, f"""SELECT s.session_id, s.source, s.created_at, s.n_traces, s.n_turns, s.outcome, s.city, s.state, s.thread_pos,
                      (SELECT GROUP_CONCAT(DISTINCT e.intent_id) FROM session_episode e WHERE e.session_id=s.session_id AND e.kind='goal' AND e.intent_id IS NOT NULL AND e.intent_id!='UNKNOWN') AS intents,
                      (SELECT c.label FROM session_cluster_membership m JOIN cluster_master c ON c.cluster_id=m.cluster_id WHERE m.session_id=s.session_id AND m.family='segment') AS segment,
                      (SELECT c.cluster_id FROM session_cluster_membership m JOIN cluster_master c ON c.cluster_id=m.cluster_id WHERE m.session_id=s.session_id AND m.family='segment') AS segment_id,
                      (SELECT t.user_text FROM conversation_turn t WHERE t.session_id=s.session_id AND t.user_text IS NOT NULL AND length(t.user_text)>12 ORDER BY t.seq LIMIT 1) AS first_words
                      {base} ORDER BY s.source DESC, s.created_at, s.session_id LIMIT ? OFFSET ?""", args + [limit, offset])
    names = _names(con)
    for r in rows:
        r["intent_names"] = [names.get(i, i) for i in (r.pop("intents") or "").split(",") if i]
    return {"total": total, "rows": rows, "limit": limit, "offset": offset, "note": note}


# ------------------------------------------------------------------ traces
def traces(con, p):
    f, a = src(p)
    g = lambda k: (p.get(k) or [None])[0]
    where, args = [], []
    if g("session"):
        where.append("t.session_id=?"); args.append(g("session"))
    if g("status"):
        where.append("t.status_code=?"); args.append(g("status"))
    if g("cluster"):
        where.append("t.session_id IN (SELECT session_id FROM session_cluster_membership WHERE cluster_id=? AND family='segment')"); args.append(int(g("cluster")))
    w = (" AND " + " AND ".join(where)) if where else ""
    limit = min(int(g("limit") or 50), 200); offset = int(g("offset") or 0)
    args = list(a) + args
    src_ok = "" if not a else " AND t.session_id IN (SELECT session_id FROM conversation_session s WHERE 1=1 " + f + ")"   # no join: paging by rowid stays cheap
    base = f"FROM conversation_trace t WHERE 1=1 {src_ok} {w}"
    if not where:                                    # exact and cheap: traces are counted per session at ingest
        total = con.execute(f"SELECT COALESCE(SUM(n_traces),0) FROM conversation_session s WHERE 1=1 {f}", a).fetchone()[0]
    else:
        total = con.execute(f"SELECT COUNT(*) {base}", args).fetchone()[0]
    rows = q(con, f"""SELECT t.trace_id, t.session_id, t.turn_no, t.seq, t.created_at, t.status_code, t.is_complete, t.n_spans,
                      (SELECT s.source FROM conversation_session s WHERE s.session_id=t.session_id) AS source,
                      (SELECT SUBSTR(COALESCE(x.user_text, x.agent_text, x.event_value), 1, 140) FROM conversation_turn x WHERE x.trace_id=t.trace_id ORDER BY x.seq LIMIT 1) AS text
                      {base} ORDER BY t.rowid LIMIT ? OFFSET ?""", args + [limit, offset])
    return {"total": total, "rows": rows, "limit": limit, "offset": offset}


def trace_block(con, sid):
    """Traces of one session in processing order, with their spans (shown above the turns in the session view)."""
    tr = q(con, "SELECT trace_id, turn_no, seq, created_at, status_code, is_complete, n_spans FROM conversation_trace WHERE session_id=? ORDER BY created_at, turn_no", (sid,))
    sp = defaultdict(list)
    for r in q(con, "SELECT trace_id, depth, type, name FROM trace_span WHERE session_id=? ORDER BY rowid", (sid,)):
        sp[r["trace_id"]].append(r)
    for t in tr:
        t["spans"] = sp.get(t["trace_id"], [])[:60]
    return tr
