"""Customer segments: five session-level k-means clusters, each with an overall (Priority) score.

Why this module exists (objective 2 of the brief): put every session into ONE of five clusters a business owner can act on:
  buy      Intent to buy: upgrade and new products
  price    Plan change and price shopping
  churn    Churn risk
  frustr   Frustrated: high friction
  routine  Routine service (billing, payments, account)

Method
  1. Features per session (all from signals/intents produced upstream; ground truth is never read):
     binary signal flags, friction score, outcome flags, repeat contact, primary-intent L1 flags.  Standardised, then weighted
     (system friction x0.35 because it is in most sessions; the customer's own frustration words x1.5).
  2. k-means with k=5, started from ARCHETYPE seeds (centre of the sessions matching each archetype rule, priority
     churn > buy > price > frustrated > routine).  Seeded start = repeatable result; k-means then moves the centres.
  3. Each fitted centre is named by the archetype it is closest to (Hungarian match, so names are unique).
  4. Stability = mean Jaccard of matched members over bootstrap refits (same method as the other families).
  5. Overall score = the same six dimensions and weights as pattern scoring (config.SCORE_WEIGHTS), computed for the cluster.
k-means is the only clustering algorithm (AGENTS.md decision log 2026-11-19).
"""
import json, math
from collections import Counter, defaultdict
import numpy as np
from scipy.optimize import linear_sum_assignment
from sklearn.cluster import KMeans
from sklearn.metrics import silhouette_score
from sklearn.preprocessing import normalize
from . import db
from .config import VERSIONS, SCORE_WEIGHTS, SCORING_VERSION, K_ANON, MIN_STABILITY, CLUSTER_SEED, N_BOOT
from .cluster import _save_clusters

ARCHETYPES = [   # key, label, one-line meaning, business relevance (config-style constant, provisional)
    ("buy", "Intent to buy: upgrade and new products", "Asks about a device upgrade or replacement, adding a line, travel or home internet.", .85),
    ("price", "Plan change and price shopping", "Compares plans or prices, asks about plan features or a cheaper option.", .80),
    ("churn", "Churn risk", "Says they want to cancel or leave, repeats the same unresolved issue, or complains.", .90),
    ("frustr", "Frustrated: high friction", "Says they are frustrated, repeats themselves, or gives up; usually with failed verification, loops or silence.", .70),
    ("routine", "Routine service", "Billing, payment and account questions with no buying, price or churn signal.", .40),
]
KEYS = [a[0] for a in ARCHETYPES]
BUY_S = ["upgrade_device", "device_replacement", "add_line", "multi_line_expansion", "travel_intl", "hotspot_home_internet"]
PRICE_S = ["price_sensitivity", "feature_comparison", "plan_question"]
CHURN_S = ["churn_intent", "repeat_same_issue", "complaint", "dispute"]
FRIC_S = ["frustration", "confusion", "escalation_request", "auth_failure", "agent_loop", "no_input", "customer_repeat", "tool_failure", "abandoned"]
SIGNALS = BUY_S + PRICE_S + CHURN_S + FRIC_S              # `willingness` is deliberately NOT a feature: it is the conversion proxy we report
ARCH_SIGNALS = {"buy": BUY_S, "price": PRICE_S, "churn": CHURN_S, "frustr": ["frustration", "customer_repeat", "confusion", "abandoned"], "routine": []}
L1 = ["PLAN", "DEVICE", "ADDSVC", "RETENTION", "ESCALATION", "BILL", "PAY", "REFUND", "ACCT", "SERVICE"]
FEATURES = SIGNALS + ["friction", "esc_outcome", "abandon_outcome", "repeat_contact"] + [f"l1_{x}" for x in L1]


def _matrix(con):
    sids = [r[0] for r in con.execute("SELECT session_id FROM conversation_session ORDER BY session_id")]
    pos = {s: i for i, s in enumerate(sids)}
    X = np.zeros((len(sids), len(FEATURES)), dtype=np.float32)
    col = {f: j for j, f in enumerate(FEATURES)}
    for sid, typ in con.execute(f"SELECT DISTINCT session_id, type FROM session_signal WHERE type IN ({','.join('?' * len(SIGNALS))})", SIGNALS):
        X[pos[sid], col[typ]] = 1
    for sid, fr, rep in con.execute("SELECT session_id, friction, repeat_contact FROM session_feature"):
        if sid in pos:
            X[pos[sid], col["friction"]] = fr or 0; X[pos[sid], col["repeat_contact"]] = 1 if rep else 0
    for sid, out in con.execute("SELECT session_id, outcome FROM conversation_session"):
        if out == "escalated": X[pos[sid], col["esc_outcome"]] = 1
        elif out == "abandoned": X[pos[sid], col["abandon_outcome"]] = 1
    for sid, iid in con.execute("SELECT session_id, intent_id FROM session_intent WHERE role='primary'"):
        l1 = (iid or "").split(".")[0]
        if f"l1_{l1}" in col and sid in pos:
            X[pos[sid], col[f"l1_{l1}"]] = 1
    return sids, X


# System friction (handoffs, loops, failed verification, escalations) is present in most sessions of the real sample, so it is
# down-weighted; the customer's own words (frustration, repeating themselves, giving up) are up-weighted.
W_LOW = ["auth_failure", "agent_loop", "escalation_request", "esc_outcome", "friction", "no_input", "tool_failure"]
W_HIGH = ["frustration", "customer_repeat", "confusion", "abandoned", "abandon_outcome"]
WEIGHTS = np.array([.35 if f in W_LOW else 1.5 if f in W_HIGH else 1.0 for f in FEATURES], dtype=np.float32)


def _seed_masks(X):
    c = {f: X[:, j] for j, f in enumerate(FEATURES)}
    any_ = lambda names: np.any([c[n] > 0 for n in names], axis=0)
    churn = any_(["churn_intent"]) | (c["l1_RETENTION"] > 0) | ((c["repeat_same_issue"] > 0) & (c["complaint"] > 0))
    buy = (any_(BUY_S) | (c["l1_DEVICE"] > 0) | (c["l1_ADDSVC"] > 0)) & ~churn
    price = (any_(PRICE_S) | (c["l1_PLAN"] > 0)) & ~churn & ~buy
    # handoffs, failed verification and loops are present in most sessions of the real sample (79% escalate), so they cannot define
    # "frustrated"; the customer's own words (frustration, repeating themselves) or giving up (abandoned) do
    frus = any_(["frustration", "customer_repeat", "abandoned"]) & ~churn & ~buy & ~price
    routine = ~(churn | buy | price | frus)
    return {"buy": buy, "price": price, "churn": churn, "frustr": frus, "routine": routine}


def _fit(Z, seeds, seed):
    return KMeans(len(seeds), init=seeds, n_init=1, max_iter=200, random_state=seed).fit(Z)


def _boot_stability(Z, labels, seeds, seed, n_boot=N_BOOT, frac=.8):
    rng = np.random.default_rng(seed); k = len(seeds)
    ref = np.vstack([Z[labels == j].mean(0) for j in range(k)])
    jac = np.zeros((n_boot, k))
    for b in range(n_boot):
        idx = rng.choice(Z.shape[0], int(frac * Z.shape[0]), replace=False)
        km = _fit(Z[idx], ref, seed + b)                    # warm start from the reference centres: refit, then match
        sim = normalize(ref) @ normalize(km.cluster_centers_).T
        r, c = linear_sum_assignment(-sim); m = dict(zip(r, c))
        for j in range(k):
            a = set(np.where(labels[idx] == j)[0]); bb = set(np.where(km.labels_ == m[j])[0])
            jac[b, j] = len(a & bb) / max(1, len(a | bb))
    return jac.mean(0)


clip = lambda x: max(0.0, min(1.0, x))


def _context(con, sids):
    """Per-session week/city/has-follow-up/primary intent, loaded once for all clusters."""
    pos = {s: i for i, s in enumerate(sids)}
    n = len(sids)
    week = np.zeros(n, dtype=np.int32); city = [None] * n; followed = np.zeros(n, dtype=bool); prim = [None] * n
    rows = con.execute("SELECT session_id, week, city, previous_session_id FROM conversation_session").fetchall()
    prev = {r[3] for r in rows if r[3]}
    for sid, wk, cty, _ in rows:
        i = pos[sid]
        try: week[i] = int(wk)
        except (TypeError, ValueError): week[i] = 0
        city[i] = cty or "?"; followed[i] = sid in prev
    for sid, iid, cf in con.execute("SELECT session_id, intent_id, confidence FROM session_intent WHERE role='primary'"):
        prim[pos[sid]] = (iid, cf or 0)
    return week, city, followed, prim


def cluster_scores(ctx, idx, n_all, stability, silhouette, rel):
    """Six dimensions in [0,1] for one cluster + provisional composite (Priority Score). Formulas mirror scoring.py."""
    week, city, followed, prim = ctx
    n = len(idx)
    reach = clip(n / n_all / 0.35)
    rep = float(followed[idx].mean()) if n else 0.0
    recurrence = clip(2.5 * rep)
    ws = np.unique(week); last, early = ws[-4:], ws[:-4]
    in_c = np.zeros(len(week), dtype=bool); in_c[idx] = True
    share = lambda W: in_c[np.isin(week, W)].mean() if np.isin(week, W).any() else 0.0
    trend = clip((share(last) / share(early) - 1) / 2) if len(early) and share(early) else 0.0
    conf = float(np.mean([prim[i][1] for i in idx if prim[i]] or [.7]))
    evidence = (clip(stability) + clip(silhouette / .5) + clip(conf) + clip(n / (K_ANON * 10))) / 4
    cc = Counter(city[i] for i in idx)
    tot = sum(cc.values()) or 1; k = len(cc)
    hhi = sum((v / tot) ** 2 for v in cc.values())
    geo = clip(((hhi - 1 / k) / (1 - 1 / k)) * 4) if k > 1 else 0.0
    dims = {"prevalence": reach, "recurrence": recurrence, "trend": trend, "evidence_strength": evidence, "business_relevance": rel, "geo_concentration": geo}
    comp = sum(SCORE_WEIGHTS[x] * v for x, v in dims.items()) / sum(SCORE_WEIGHTS.values())
    return {k_: round(v, 4) for k_, v in dims.items()}, round(comp, 4), round(rep, 4)


SEGMENT_ID_BASE = 9000          # fixed cluster ids 9001..9005 (one per archetype): stable across refits and rebuilds


def run(con, tax=None):
    with db.stage(con, "segments", {**VERSIONS, "scoring": SCORING_VERSION}) as (run_id, stats):
        con.execute("DELETE FROM session_cluster_membership WHERE family='segment'")
        sids, X = _matrix(con)
        if len(sids) < 200:
            stats["segments"] = "skipped (too few sessions)"; return stats
        Z = (((X - X.mean(0)) / (X.std(0) + 1e-6)) * WEIGHTS).astype(np.float32)
        masks = _seed_masks(X)
        seeds = np.vstack([Z[masks[k]].mean(0) if masks[k].sum() >= K_ANON else np.zeros(Z.shape[1]) for k in KEYS]).astype(np.float32)
        km = _fit(Z, seeds, CLUSTER_SEED)
        labels = km.labels_
        sim = normalize(km.cluster_centers_) @ normalize(seeds + 1e-9).T          # name each fitted centre by its nearest archetype
        r, c = linear_sum_assignment(-sim)
        arch_of = {int(i): int(j) for i, j in zip(r, c)}
        sub = np.random.default_rng(CLUSTER_SEED).choice(len(Z), min(8000, len(Z)), replace=False)
        sil = float(silhouette_score(Z[sub], labels[sub], sample_size=min(4000, len(sub)), random_state=CLUSTER_SEED))
        stab = _boot_stability(Z, labels, seeds, CLUSTER_SEED)
        ctx = _context(con, sids)
        col = {f: j for j, f in enumerate(FEATURES)}
        norms = np.linalg.norm(Z, axis=1) + 1e-9
        out, mem_rows = [], []
        for ci in range(len(KEYS)):
            key, label, meaning, rel = ARCHETYPES[arch_of[ci]]
            cid = SEGMENT_ID_BASE + arch_of[ci] + 1
            idx = np.where(labels == ci)[0]
            ctr = km.cluster_centers_[ci]
            cos = (Z[idx] @ ctr) / (norms[idx] * (np.linalg.norm(ctr) + 1e-9))
            glob = X.mean(0)
            sigs = [(f, round(float(X[idx, col[f]].mean()), 3), round(float(X[idx, col[f]].mean() / max(glob[col[f]], 1e-9)), 2))
                    for f in ARCH_SIGNALS[key] if X[idx, col[f]].mean() >= .02]
            top_sig = sorted(sigs, key=lambda t: -(t[1] * math.log(1 + t[2])))[:6]
            ic = Counter(ctx[3][i][0] for i in idx if ctx[3][i])
            dims, comp, rep7 = cluster_scores(ctx, idx, len(sids), float(stab[ci]), sil, rel)
            out.append(dict(stable_id=cid, label=label, size=len(idx), sessions=len(idx), terms=[], intents=[(k, v) for k, v in ic.most_common(6)],
                            signals=top_sig, stability=float(stab[ci]), silhouette=sil, esc=float(X[idx, col["esc_outcome"]].mean()),
                            abn=float(X[idx, col["abandon_outcome"]].mean()), centroid=ctr,
                            profile={"archetype": key, "meaning": meaning, "scores": dims, "priority": comp, "repeat_7d": rep7,
                                     "share": round(len(idx) / len(sids), 4), "seed_size": int(masks[key].sum()), "k": len(KEYS),
                                     "scoring": SCORING_VERSION}))
            mem_rows += [("session", sids[i], sids[i], cid, "segment", float(cs), run_id) for i, cs in zip(idx, cos)]
        _save_clusters(con, run_id, "segment", out)
        con.executemany("INSERT INTO session_cluster_membership VALUES(?,?,?,?,?,?,?)", mem_rows)
        stats["segments"] = {"k": len(KEYS), "silhouette": round(sil, 3), "sizes": {o["profile"]["archetype"]: o["size"] for o in out},
                             "stability": {o["profile"]["archetype"]: round(o["stability"], 3) for o in out},
                             "priority": {o["profile"]["archetype"]: o["profile"]["priority"] for o in out}}
    return stats
