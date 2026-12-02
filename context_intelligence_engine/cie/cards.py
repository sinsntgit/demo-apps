"""WP10 evidence cards: business-reviewable units built from scored patterns.

Each card: title, observation, population (support/denominator), period, scope, trend, 3-5 sanitised quotes with
session/turn/trace references, confidence, separate score dimensions + provisional composite, KPI hypothesis, action
hypothesis, caveats, data origin, governance (versions, run), review status. Cards are versioned by pattern_key:
a rerun with changed numbers creates version n+1, closes the old one (valid_to, superseded_by) and carries review status.
"""
import datetime as dt, hashlib, json, re
from collections import Counter
from . import db
from .config import SCORE_WEIGHTS, VERSIONS, MAX_CARDS, MAX_CARDS_PER_SUBJECT, SCORING_VERSION, K_ANON, CARD_KIND_CAPS
from .lexicon import PII_PATTERNS, QUOTE_MASKS
from .scoring import scores_for

KPI = {"buying": "Qualified opportunity volume; conversion proxy; unmet-need share",
       "need": "Qualified opportunity volume; unmet-need share",
       "value": "Opportunity density; acceptance proxy (revenue per eligible session needs Phase-2 data)",
       "risk": "Repeat-contact rate; escalation rate; save-rate proxy",
       "friction": "Escalation rate; abandonment; containment",
       "temporal": "Repeat-contact rate; next-contact intent mix",
       "geo": "City-level intent mix; emerging local demand; regional opportunity gap"}
METRIC_LABEL = {"escalation_rate": "Escalation to a human", "abandon_rate": "Abandonment", "repeat_contact_7d": "Thread-linked repeat contact (7 days)",
                "auth_failure_rate": "Authentication failure", "opportunity_density": "Buying/value signal density"}


clip_ = lambda x: max(0.0, min(1.0, x))


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def sanitise(text):
    for ph, rx in PII_PATTERNS:
        text = rx.sub(ph, text)
    for rx, ph in QUOTE_MASKS:
        text = rx.sub(ph, text)
    return re.sub(r"\s+", " ", text).strip()


def _cell_sessions(con, p, limit=400):
    k, s, dv = p["kind"], p["subject"], p["dim_value"]
    base = """SELECT s.session_id, s.source FROM conversation_session s JOIN session_intent si ON si.session_id=s.session_id AND si.role='primary'
              LEFT JOIN session_feature f ON f.session_id=s.session_id WHERE """
    mcond = {"escalation_rate": "s.outcome='escalated'", "abandon_rate": "s.outcome='abandoned'", "auth_failure_rate": "f.n_auth_failures>0",
             "repeat_contact_7d": "EXISTS(SELECT 1 FROM conversation_session n WHERE n.previous_session_id=s.session_id)",
             "opportunity_density": "f.opp_flag=1"}.get(p["metric"], "1=1")
    if k == "geo_mix":
        q, a = base + "si.intent_id=? AND s.city=?", (s, dv)
    elif k == "segment_mix":
        q, a = base + "si.intent_id=? AND f.segment=?", (s, dv)
    elif k == "risk_rate" and p["subject_type"] == "intent":
        q, a = base + f"si.intent_id=? AND {mcond}", (s,)
    elif k in ("risk_rate", "opportunity"):
        q, a = base + f"s.city=? AND {mcond}", (dv,)
    elif k == "emerging":
        col = "s.city" if p["dim_type"] == "city" else "s.region"
        q, a = base + f"si.intent_id=? AND {col}=?", (s, dv)
    elif k == "sequence":
        a_, b_ = s.split(">")
        q = base + "si.intent_id=? AND EXISTS(SELECT 1 FROM session_intent pi WHERE pi.session_id=s.previous_session_id AND pi.role='primary' AND pi.intent_id=?)"
        a = (b_, a_)
    else:
        return []
    return con.execute(q + " ORDER BY s.source DESC, s.session_id LIMIT ?", (*a, limit)).fetchall()


def _quotes(con, p, sessions, n=5):
    subj = p["subject"].split(">")[-1] if p["kind"] == "sequence" else p["subject"]
    want = {"escalation_rate": "escalation_request", "abandon_rate": "no_input", "repeat_contact_7d": "repeat_contact_language",
            "auth_failure_rate": "auth_failure", "opportunity_density": "willingness"}.get(p["metric"])
    out, seen_text = [], set()
    for sid, src in sessions:
        row = None
        if want:
            row = con.execute("""SELECT t.seq, t.turn_no, t.trace_id, t.user_text FROM session_signal x JOIN conversation_turn t ON t.session_id=x.session_id AND t.seq=x.seq
                                 WHERE x.session_id=? AND x.type=? AND t.user_text IS NOT NULL AND length(t.user_text)>12 LIMIT 1""", (sid, want)).fetchone()
        if not row and p["subject_type"] in ("intent", "intent_pair"):
            row = con.execute("""SELECT t.seq, t.turn_no, t.trace_id, t.user_text FROM turn_intent ti JOIN conversation_turn t ON t.session_id=ti.session_id AND t.seq=ti.seq
                                 WHERE ti.session_id=? AND ti.intent_id=? AND t.user_text IS NOT NULL AND length(t.user_text)>12 LIMIT 1""", (sid, subj)).fetchone()
        if not row:
            row = con.execute("""SELECT t.seq, t.turn_no, t.trace_id, t.user_text FROM session_signal x JOIN conversation_turn t ON t.session_id=x.session_id AND t.seq=x.seq
                                 WHERE x.session_id=? AND t.user_text IS NOT NULL AND length(t.user_text)>15 ORDER BY x.confidence DESC LIMIT 1""", (sid,)).fetchone()
        if not row:
            continue
        q = sanitise(row[3])
        if q.lower() in seen_text:
            continue
        seen_text.add(q.lower())
        out.append((sid, row[0], row[1], row[2], q, src))
        if len(out) >= n:
            break
    return out


def _text(p, names):
    lab, dv, lift = p["subject_label"], p["dim_value"], p["lift_shrunk"] or 0
    r, b = p["rate"] or 0, p["baseline"] or 0
    k = p["kind"]
    if k == "geo_mix":
        return (f"{lab} is {lift:.1f}x more common in {dv}",
                f"{r:.1%} of customer needs from {dv} service locations are '{lab}' ({p['support']} of {p['denominator']} thread-needs) vs {b:.1%} across all locations.",
                f"{dv} (service location)")
    if k == "segment_mix":
        return (f"{lab} concentrates in the {dv} segment", f"{r:.1%} of {dv} needs are '{lab}' vs {b:.1%} overall ({p['support']} of {p['denominator']}).", f"{dv} segment")
    if k == "risk_rate":
        m = METRIC_LABEL.get(p["metric"], p["metric"])
        who = f"'{lab}' calls" if p["subject_type"] == "intent" else f"calls from {dv}"
        word = "higher" if lift >= 1 else "lower"
        return (f"{m} is {lift:.1f}x {word} for {who}" if lift >= 1 else f"{m} is {1 / max(lift, 1e-6):.1f}x lower for {who}",
                f"{m}: {r:.1%} of {who} ({p['support']} of {p['denominator']}) vs {b:.1%} on average.", dv if p["subject_type"] == "city" else "all locations")
    if k == "opportunity":
        ex = json.loads(p["extra"] or "{}")
        return (f"{dv} shows {lift:.1f}x the buying/value signal density",
                f"{r:.1%} of {dv} sessions carry a buying or value signal vs {b:.1%} overall; {ex.get('conversion_proxy', 0):.0%} of those include explicit willingness (conversion proxy).",
                f"{dv} (service location)")
    if k == "emerging":
        return (f"{lab} is surging in {dv} ({p['trend']:.1f}x)",
                f"In {p['period']}, {r:.1%} of needs in {dv} were '{lab}' vs {b:.1%} in the prior weeks ({p['support']} of {p['denominator']}).", f"{dv} ({p['dim_type']})")
    if k == "sequence":
        a, bb = lab.split(" → ")
        return (f"'{a}' is often followed by '{bb}'",
                f"{r:.1%} of follow-up contacts after '{a}' are '{bb}' ({p['support']} of {p['denominator']}) vs {b:.1%} of all follow-ups (thread-linked).",
                "thread-linked follow-ups")
    return (lab, "", dv)


def _hypothesis(p):
    fam, k = p["family"], p["kind"]
    if k == "sequence":
        return ("The first contact predicts the next one. Resolving or pre-empting the first need could prevent the follow-up.",
                "Investigate a proactive step after the first contact (callback, status message, retention offer) and test it on the cohort.")
    if fam == "buying":
        return ("Recurring local demand that the agent does not convert today: a qualified upsell/cross-sell opportunity hypothesis.",
                "Review whether the agent offers the relevant product in this scope; pilot a targeted offer and track the conversion proxy.")
    if fam == "value":
        return ("Price/value language concentrates here: a retention-and-value hypothesis (right-sizing, discounts, loyalty offers).",
                "Check plan-fit tooling and offer eligibility for this scope; measure acceptance proxy before and after.")
    if fam in ("risk", "friction", "temporal"):
        return ("Friction or unresolved contact concentrates here: a retention-risk hypothesis.",
                "Inspect the transcripts behind this card; fix the failing step (authentication, tool, policy) or add a guided path, then monitor escalation/repeat rates.")
    return ("A recurring customer need concentrates in this scope.", "Review self-service coverage and agent flows for this need in this scope.")


SEG_FAMILY = {"buy": "buying", "price": "value", "churn": "risk", "frustr": "friction", "routine": "need"}
SEG_PROPENSITY = {   # archetype -> (headline metric key, label, SQL for the numerator over cluster members)
    "buy": ("willingness", "Explicit willingness to proceed (conversion proxy)"),
    "price": ("willingness", "Explicit willingness to proceed (acceptance proxy)"),
    "churn": ("repeat", "Repeat contact (thread-linked follow-up)"),
    "frustr": ("repeat", "Repeat contact (thread-linked follow-up)"),
    "routine": ("repeat", "Repeat contact (thread-linked follow-up)"),
}
SEG_TEXT = {
    "buy": ("Customers here are asking for something to buy: a new device, an extra line, travel or home internet.",
            "Make sure the agent can quote and complete the relevant offer in the same conversation; pilot a targeted offer and track the conversion proxy."),
    "price": ("These customers are comparing plans or looking for a cheaper or better-fitting plan.",
              "Check plan-fit tooling and offer eligibility; test a right-sizing offer and track the acceptance proxy."),
    "churn": ("These customers say they want to cancel, or keep returning with the same unresolved issue.",
              "Route to a retention path early; review the transcripts behind this card and test a save offer on this group."),
    "frustr": ("These customers voice frustration, repeat themselves or give up before the issue is solved.",
               "Find the step where they get stuck (verification, loops, silence) and fix or add a guided path; monitor repeat contact."),
    "routine": ("Everyday billing, payment and account questions with no buying, price or churn signal.",
                "Candidates for self-service deflection; keep the agent fast and accurate here."),
}


def _wilson(k, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p = k / n; d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d; h = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** .5) / d
    return max(0.0, c - h), min(1.0, c + h)


def _two_prop_p(k1, n1, k2, n2):
    import math
    if min(n1, n2) == 0:
        return 1.0
    p = (k1 + k2) / (n1 + n2); se = math.sqrt(max(p * (1 - p) * (1 / n1 + 1 / n2), 1e-12))
    z = abs(k1 / n1 - k2 / n2) / se
    return math.erfc(z / math.sqrt(2))


def segment_cards(con):
    """One evidence card per published k-means segment: the propensity (rate with 95% CI) of a headline outcome vs the rest of the book."""
    import math
    out = []
    n_all = con.execute("SELECT COUNT(*) FROM conversation_session").fetchone()[0]
    will_all = con.execute("SELECT COUNT(DISTINCT session_id) FROM session_signal WHERE type='willingness'").fetchone()[0]
    rep_all = con.execute("SELECT COUNT(DISTINCT previous_session_id) FROM conversation_session WHERE previous_session_id IS NOT NULL").fetchone()[0]
    for c in con.execute("SELECT * FROM cluster_master WHERE family='segment' AND published=1 ORDER BY stable_id"):
        prof = json.loads(c["profile"]); key = prof["archetype"]; cid = c["cluster_id"]; n = c["sessions"]
        mkey, mlabel = SEG_PROPENSITY[key]
        if mkey == "willingness":
            k = con.execute("SELECT COUNT(DISTINCT m.session_id) FROM session_cluster_membership m JOIN session_signal x ON x.session_id=m.session_id AND x.type='willingness' WHERE m.cluster_id=?", (cid,)).fetchone()[0]
            K = will_all
        else:
            k = con.execute("SELECT COUNT(*) FROM session_cluster_membership m WHERE m.cluster_id=? AND EXISTS(SELECT 1 FROM conversation_session s WHERE s.previous_session_id=m.session_id)", (cid,)).fetchone()[0]
            K = rep_all
        rate, base_rest = k / n, (K - k) / max(1, n_all - n)
        lo, hi = _wilson(k, n); lift = rate / max(base_rest, 1e-9); pval = _two_prop_p(k, n, K - k, n_all - n)
        sigs = [s[0] for s in json.loads(c["top_signals"] or "[]")][:4] or ["billing_clarification", "payment_issue", "account_access", "refund_credit"]
        quotes, seen = [], set()
        for (sid,) in con.execute("SELECT session_id FROM session_cluster_membership WHERE cluster_id=? ORDER BY similarity DESC LIMIT 400", (cid,)):
            row = con.execute(f"""SELECT t.seq, t.turn_no, t.trace_id, t.user_text, s.source FROM session_signal x JOIN conversation_turn t ON t.session_id=x.session_id AND t.seq=x.seq
                                  JOIN conversation_session s ON s.session_id=x.session_id WHERE x.session_id=? AND x.type IN ({','.join('?' * len(sigs))})
                                  AND t.user_text IS NOT NULL AND length(t.user_text)>15 LIMIT 1""", (sid, *sigs)).fetchone() if sigs else None
            if not row:
                continue
            q = sanitise(row[3])
            nk = re.sub(r"\b(uh|um|so|you know)\b|[^a-z ]", " ", q.lower()); nk = re.sub(r"\b(\w+)( \1\b)+", r"\1", nk); nk = " ".join(nk.split())
            if nk in seen or len(nk) < 12:
                continue                                          # near-duplicate (disfluency variants) or too short to read
            seen.add(nk); quotes.append((sid, row[0], row[1], row[2], q, row[4]))
            if len(quotes) >= 5:
                break
        if len(quotes) < 3:
            continue
        srcs = {r[0] for r in con.execute("SELECT DISTINCT s.source FROM session_cluster_membership m JOIN conversation_session s ON s.session_id=m.session_id WHERE m.cluster_id=? LIMIT 5", (cid,))}
        origin = "verizon_sample" if srcs == {"verizon_sample"} else "synthetic" if "verizon_sample" not in srcs else "mixed"
        d0, d1 = con.execute("SELECT MIN(s.day), MAX(s.day) FROM session_cluster_membership m JOIN conversation_session s ON s.session_id=m.session_id WHERE m.cluster_id=?", (cid,)).fetchone()
        sig_ = clip_(-math.log10(max(pval, 1e-300)) / 10); tight = clip_(1 - (hi - lo) / max(rate, 1e-6))
        ev = (sig_ + tight + clip_(c["stability"]) + clip_(len(quotes) / 3)) / 4
        conf = "High" if ev >= .75 else "Medium" if ev >= .55 else "Low"
        dims = dict(prof["scores"]); dims["evidence_strength"] = round(ev, 4)
        w = SCORE_WEIGHTS; comp = round(sum(w[x] * v for x, v in dims.items()) / sum(w.values()), 4)
        direction = f"{lift:.1f}x the rest of the book" if lift >= 1 else f"{1 / max(lift, 1e-9):.1f}x lower than the rest of the book"
        title = f"{c['label']}: {rate:.0%} propensity of {'willingness to proceed' if mkey == 'willingness' else 'a repeat contact'}"
        obs = (f"{n:,} sessions ({prof['share']:.0%} of all) fall in this k-means cluster. {mlabel}: {rate:.1%} (95% CI {lo:.1%} to {hi:.1%}), "
               f"{direction} ({base_rest:.1%}). Defining signals: {', '.join(sigs) if json.loads(c['top_signals'] or '[]') else 'none (no buying, price, churn or frustration signal)'}.")
        hyp, action = SEG_TEXT[key]
        caveats = ["Cluster membership is a statistical grouping (k-means, k=5), not a label a customer chose.",
                   "The propensity is a behavioural PROXY from the conversation: no billing, order or churn outcome is observed in Phase 1.",
                   "Repeat contact is thread-linked via previous_session_id only; unlinked repeat calls are missed."]
        if origin != "verizon_sample":
            caveats.insert(0, "Built on SYNTHETIC conversations: counts and rates describe the generated population, not Verizon customers.")
        metrics = {"support": k, "denominator": n, "rate": rate, "baseline": base_rest, "lift": lift, "lift_shrunk": lift, "ci_lo": lo, "ci_hi": hi, "pval": pval, "qval": pval,
                   "metric": mkey, "metric_label": mlabel}
        h = hashlib.sha1((json.dumps({x: round(v, 4) if isinstance(v, float) else v for x, v in metrics.items()}, sort_keys=True) + obs).encode()).hexdigest()
        out.append(dict(key=f"segment:{key}", family=SEG_FAMILY[key], title=title, obs=obs, scope="All service locations", period=f"{d0} to {d1}",
                        trend=f"Demand Momentum {dims['trend']:.2f} (last 4 weeks vs earlier weeks)", conf=conf, hyp=hyp, action=action,
                        kpi=KPI.get(SEG_FAMILY[key], KPI["need"]), caveats=caveats, scores=dims, composite=comp, metrics=metrics, origin=origin,
                        pop=f"{k} of {n}", quotes=quotes, hash=h, cluster_id=cid))
    return out


def run(con):
    names = {r[0]: r[1] for r in con.execute("SELECT intent_id, name FROM dim_intent")}
    with db.stage(con, "cards", {**VERSIONS, "scoring": SCORING_VERSION}) as (run_id, stats):
        P = [dict(r) for r in con.execute("""SELECT p.*, s.value AS composite FROM pattern_master p JOIN pattern_score s ON s.pattern_id=p.pattern_id
                                             AND s.dimension='composite_provisional' ORDER BY s.value DESC""")]
        per_subject, per_kind, chosen = Counter(), Counter(), []
        for p in P:
            subj = p["subject"]
            kk = p["kind"] + ((":up" if (p["lift_shrunk"] or 1) >= 1 else ":down") if p["kind"] == "risk_rate" else "")
            if per_subject[subj] >= MAX_CARDS_PER_SUBJECT or per_kind[kk] >= CARD_KIND_CAPS.get(kk, 99):
                continue
            per_subject[subj] += 1; per_kind[kk] += 1; chosen.append(p)
            if len(chosen) >= MAX_CARDS:
                break
        active = {r["pattern_key"]: dict(r) for r in con.execute("SELECT * FROM evidence_card WHERE valid_to IS NULL")}
        new_keys, created, kept, versioned = set(), 0, 0, 0
        ts = now()
        def put(key, pattern_id, family, kind, title, obs, scope, period, trend, conf, hyp, action, kpi, caveats, sc, composite, metrics, origin, pop, quotes, gov):
            nonlocal created, versioned
            status, version = "draft", 1
            prev = active.get(key)
            if prev:
                version = prev["version"] + 1
                status = "in_review" if prev["status"] == "approved" else prev["status"]   # material change re-opens an approved card
            cur = con.execute("""INSERT INTO evidence_card(pattern_key, pattern_id, version, family, kind, title, observation, population, period, scope, trend,
                                 confidence, hypothesis, action, kpi, caveats, scores, composite, metrics, data_origin, governance, status, valid_from, run_id)
                                 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                              (key, pattern_id, version, family, kind, title, obs, pop, period, scope, trend, conf, hyp, action, kpi, json.dumps(caveats),
                               json.dumps(sc), composite, json.dumps(metrics), origin, json.dumps(gov), status, ts, run_id))
            cid = cur.lastrowid
            con.executemany("INSERT INTO evidence_ref VALUES(?,?,?,?,?,?,?)", [(cid, *q) for q in quotes])
            if prev:
                con.execute("UPDATE evidence_card SET valid_to=?, superseded_by=? WHERE card_id=?", (ts, cid, prev["card_id"]))
                versioned += 1
            else:
                created += 1

        def unchanged(key, h, quotes):
            nonlocal kept
            prev = active.get(key)
            if prev and json.loads(prev["governance"]).get("metrics_hash") == h:
                kept += 1
                if con.execute("SELECT COUNT(*) FROM evidence_ref WHERE card_id=?", (prev["card_id"],)).fetchone()[0] < 3:
                    # evidence_ref is a derived table that --rebuild clears while cards (and their reviews) are kept: restore the quotes
                    con.executemany("INSERT INTO evidence_ref VALUES(?,?,?,?,?,?,?)", [(prev["card_id"], *q) for q in quotes])
                return True
            return False

        for p in chosen:
            sess = _cell_sessions(con, p)
            quotes = _quotes(con, p, sess)
            if len(quotes) < 3 or p["denominator"] < K_ANON:
                continue                                         # governance: >=3 evidence quotes, k-anonymous cell
            new_keys.add(p["pattern_key"])
            title, obs, scope = _text(p, names)
            hyp, action = _hypothesis(p)
            sc = scores_for(con, p["pattern_id"])
            ev = sc.get("evidence_strength", 0)
            conf = "High" if ev >= .75 else "Medium" if ev >= .55 else "Low"
            srcs = Counter(src for _, src in sess)
            origin = "verizon_sample" if set(srcs) == {"verizon_sample"} else "synthetic" if "verizon_sample" not in srcs else "mixed"
            caveats = []
            if origin != "verizon_sample":
                caveats.append("Built on SYNTHETIC conversations: counts and rates describe the generated population, not Verizon customers.")
            if p["dim_type"] in ("city", "region") or p["kind"] == "opportunity":
                caveats.append("Geography = service location from an ASSUMED field contract (AGENTS.md §2.7), not where the caller was.")
            if p["metric"] in ("repeat_contact_7d",) or p["kind"] == "sequence":
                caveats.append("Repeat contact is thread-linked via previous_session_id only; unlinked repeat calls are missed.")
            if p["kind"] == "sequence":
                caveats.append("Association, not causation.")
            if p["metric"] in ("escalation_rate", "abandon_rate"):
                caveats.append("Outcomes are proxies (transfer tool / disconnect), not verified dispositions.")
            if p["support"] < 50:
                caveats.append(f"Small support ({p['support']} sessions): treat as directional.")
            caveats.append("Phase 1 proves behavioural signals and hypotheses only; no revenue, conversion or churn outcome is claimed.")
            trend = (f"{p['trend']:.1f}x recent vs prior (two-proportion test, Bonferroni over windows, BH q={p['qval']:.1e})" if p["kind"] == "emerging"
                     else f"Demand Momentum {sc.get('trend', 0):.2f} (last 4 weeks vs earlier weeks of this cell)")
            metrics = {k: p[k] for k in ("support", "denominator", "rate", "baseline", "lift", "lift_shrunk", "ci_lo", "ci_hi", "pval", "qval")}
            h = hashlib.sha1(json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in metrics.items()}, sort_keys=True).encode()).hexdigest()
            gov = {"pattern_run": p["run_id"], "card_run": run_id, "versions": VERSIONS, "scoring": SCORING_VERSION, "metrics_hash": h}
            if unchanged(p["pattern_key"], h, quotes):
                continue
            put(p["pattern_key"], p["pattern_id"], p["family"], p["kind"], title, obs, scope, p["period"], trend, conf, hyp, action,
                KPI.get(p["family"], KPI["need"]), caveats, sc, p["composite"], metrics, origin, f"{p['support']} of {p['denominator']}", quotes, gov)
        for seg in segment_cards(con):
            new_keys.add(seg["key"])
            if unchanged(seg["key"], seg["hash"], seg["quotes"]):
                continue
            put(seg["key"], None, seg["family"], "segment", seg["title"], seg["obs"], seg["scope"], seg["period"], seg["trend"], seg["conf"], seg["hyp"],
                seg["action"], seg["kpi"], seg["caveats"], seg["scores"], seg["composite"], seg["metrics"], seg["origin"], seg["pop"], seg["quotes"],
                {"card_run": run_id, "versions": VERSIONS, "scoring": SCORING_VERSION, "metrics_hash": seg["hash"]})
        retired = 0
        for key, c in active.items():
            if key not in new_keys:
                con.execute("UPDATE evidence_card SET valid_to=?, status=CASE WHEN status='approved' THEN 'retired' ELSE status END WHERE card_id=?", (ts, c["card_id"]))
                retired += 1
        stats.update(created=created, unchanged=kept, new_versions=versioned, retired=retired)
    return stats
