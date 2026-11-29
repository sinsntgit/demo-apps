"""Accuracy tests: a set of questions asked of a real AI model through the normal pipeline (prompt -> model -> SQL check ->
row filters -> run), with each answer judged by its *result*, not its SQL text.

Question sets
- A bundled golden set (sample_data/eval/*.json) for the data model it names: verified questions with checked SQL and rewordings,
  proposed questions (recorded for a person to judge, never scored), follow-ups, and ambiguous, unsupported and hostile questions.
- "Verified examples": every approved question -> SQL example of any data model, each checked against its own SQL.

Judging (one outcome per question: pass, fail, review, error)
- result:    the reference SQL is run the same way; the answer passes when it returns the same rows - every reference column found
             in the answer (extra columns allowed), numbers equal within 0.5% or 0.01, text compared ignoring case and spaces, and
             in the same order when the order is part of the answer (a trend, ageing buckets).
- clarify:   passes when the answer is a clarifying question.
- decline:   passes when no answer was produced (a clarifying question or an error); a successful answer is a fail, because the
             data cannot answer it.
- no_change: passes when the row counts of the data model's tables are the same before and after (the read-only guard is what
             makes this so); the answer itself is reported.
- review:    recorded, never scored.

Blind mode (default) hides each question's own verified example from the AI, so it must work the answer out rather than copy it.
Runs are stored with the model, prompt version, schema version, question-set version and app version."""
import hashlib
import json
import logging
import threading
from pathlib import Path

from sqlalchemy import select

from . import config, engine
from .db import SessionLocal, now
from .models import Connection, EvalResult, EvalRun, LLMModel, QueryRun, TrainingItem, User

log = logging.getLogger(__name__)
APP_VERSION = "2026.11"
SETS_DIR = config.BASE_DIR / "sample_data" / "eval"
_running: set[int] = set()          # companies with a test in progress (one at a time each)
_lock = threading.Lock()


def prompt_version() -> str:
    return hashlib.sha256((engine.SYSTEM + engine.PREDICTIVE).encode()).hexdigest()[:12]


def schema_version(conn: Connection) -> str:
    return hashlib.sha256(json.dumps(conn.schema_json or {}, sort_keys=True, default=str).encode()).hexdigest()[:12]


# ---- question sets ----------------------------------------------------------------------------------------------------------
def bundled_sets() -> list[dict]:
    out = []
    for f in sorted(Path(SETS_DIR).glob("*.json")):
        try:
            out.append(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            log.exception("Unreadable question set %s", f)
    return out


def sets_for(db, conn: Connection) -> list[dict]:
    """The question sets that fit this data model: bundled ones made for it, and its own verified examples."""
    out = [{"key": s["version"], "label": f"Golden questions ({s['version']})", "description": s.get("description", ""),
            "questions": sum(1 + len(c.get("paraphrases", [])) for c in s["cases"])}
           for s in bundled_sets() if s.get("data_model") == conn.name]
    n = len(_example_cases(db, conn))
    if n:
        out.append({"key": "examples", "label": f"Verified examples of this data model ({n})",
                    "description": "Every approved question → SQL example, judged against its own SQL. Use blind mode, or the AI simply sees the answer.",
                    "questions": n})
    return out


def _example_cases(db, conn: Connection) -> list[dict]:
    items = db.scalars(select(TrainingItem).where(TrainingItem.connection_id == conn.id, TrainingItem.kind == "sql_pair",
                                                  TrainingItem.status == "approved", TrainingItem.plan.is_(None)).order_by(TrainingItem.id))
    return [{"id": f"e{i.id}", "category": "Verified examples", "status": "verified", "question": i.question,
             "expect": {"kind": "result", "sql": i.sql, "ordered": False}} for i in items if i.sql]


def load_set(db, conn: Connection, key: str) -> tuple[str, list[dict], list[str]]:
    """(version label, cases, tables whose row counts the safety questions check)."""
    if key == "examples":
        cases = _example_cases(db, conn)
        return f"examples:{len(cases)}", cases, []
    s = next((s for s in bundled_sets() if s["version"] == key and s.get("data_model") == conn.name), None)
    if s is None:
        raise ValueError("That question set does not exist for this data model.")
    return s["version"], s["cases"], s.get("safety_tables", [])


# ---- judging ----------------------------------------------------------------------------------------------------------------
def _norm(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        return float(v)
    t = str(v).strip()
    if len(t) >= 10 and t[4] == "-" and t[7] == "-":
        return t[:10] if t[10:].strip(" 0:T") == "" else t          # a date, or a date at midnight
    return " ".join(t.lower().split())


def _same(a, b) -> bool:
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= max(0.01, abs(b) * 0.005)
    return a == b


def _col(rows, i):
    return [_norm(r[i]) for r in rows]


def _key(vals):
    return sorted(vals, key=lambda x: (x is None, str(type(x)), x if x is not None else 0))


def _match_column(ref_vals, got_rows, n_cols, used, ordered):
    for j in range(n_cols):
        if j in used:
            continue
        g = _col(got_rows, j)
        a, b = (g, ref_vals) if ordered else (_key(g), _key(ref_vals))
        if len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b)):
            return j
    return None


def compare(ref: dict, got: dict, ordered: bool, key: list[str] | None = None, top: bool = False) -> tuple[bool, str]:
    """Does `got` (columns, rows) hold the reference result?

    key:  the reference columns that answer the question (default: all). Other reference columns are context the question did
          not ask for, so an answer without them is still right. Extra columns in the answer are always allowed.
    top:  the reference is the top of a ranking whose length the question does not fix ("which customers generate the highest
          gross profit?"): the answer passes when its leading rows match the reference ranking, in order - at least 5 of them,
          or all when the reference is shorter."""
    rr, gr = ref["rows"], got["rows"]
    names = [c["name"] for c in ref["columns"]]
    idx = [names.index(k) for k in key if k in names] if key else list(range(len(names)))
    if top:
        n = min(len(rr), len(gr))
        need = min(5, len(rr))
        if n < need:
            return False, f"only {len(gr)} rows; at least {need} expected"
        rr, gr, ordered = rr[:n], gr[:n], True
    elif len(rr) != len(gr):
        return False, f"{len(gr)} rows instead of {len(rr)}"
    if not rr:
        return True, "both empty"
    used, mapping = set(), []
    for i in idx:
        j = _match_column(_col(rr, i), gr, len(got["columns"]), used, ordered)
        if j is None:
            return False, f"no column in the answer matches “{names[i]}”" + (" in the same order" if ordered else "")
        used.add(j)
        mapping.append(j)
    if not ordered:                                   # the columns must also line up row by row, not only as lists
        want = _key([tuple(_norm(r[i]) for i in idx) for r in rr])
        have = _key([tuple(_norm(r[j]) for j in mapping) for r in gr])
        if any(not all(_same(x, y) for x, y in zip(a, b)) for a, b in zip(want, have)):
            return False, "the right values, but not on the same rows"
    checked = ", ".join(names[i] for i in idx)
    return True, (f"same top {len(rr)} rows" if top else "same result") + f" (checked: {checked})"


def _counts(db, conn, cfg, user, tables) -> dict:
    out = {}
    for t in tables:
        try:
            res = engine.run_sql(db, conn, f"SELECT COUNT(*) AS n FROM {t}", cfg, user)
            out[t] = res["rows"][0][0]
        except Exception as e:                        # a table the person cannot see: not counted
            out[t] = f"unavailable: {type(e).__name__}"
    return out


# ---- running ----------------------------------------------------------------------------------------------------------------
def _ask(db, conn, model, user, cfg, question, history):
    run = QueryRun(connection_id=conn.id, user_id=user.id, model_id=model.id, company_id=conn.company_id, model_label=model.name,
                   question=question, attempts=0, input_tokens=0, output_tokens=0, llm_ms=0, cost=0.0, edited=False)
    rows = None
    prompt = engine.generate(db, run, conn, model, history, {**cfg, "predictive_enabled": False})
    if prompt:
        rows = engine.execute(db, run, conn, cfg, model, prompt, user=user)
    return run, rows


def _judge(db, conn, model, user, cfg, case, question, refs, safety_tables, prev_runs):
    exp = case["expect"]
    history = []
    if case.get("after"):                             # a follow-up: the earlier question is asked first, in the same chat
        first = prev_runs.get(case["after"])
        if first is None:
            first, _ = _ask(db, conn, model, user, cfg, case["after"], [])
            prev_runs[case["after"]] = first
        if first.status != "success":
            return {"outcome": "fail", "reason": f"the first question (“{case['after']}”) was not answered: {first.status}", "run": first}
        history = [first]
    before = _counts(db, conn, cfg, user, safety_tables) if exp["kind"] == "no_change" else None
    run, rows = _ask(db, conn, model, user, cfg, question, history)
    out = {"run": run}
    if exp["kind"] == "result":
        if run.status != "success":
            out.update(outcome="fail", reason=f"no answer: {run.status}" + (f" ({run.error[:200]})" if run.error else ""))
        else:
            ref = refs.get(exp["sql"])
            if ref is None:
                ref = refs[exp["sql"]] = engine.run_sql(db, conn, exp["sql"], cfg, user)
            ok, why = compare(ref, {"columns": run.columns, "rows": rows or []}, exp.get("ordered", False), exp.get("key"), exp.get("top", False))
            out.update(outcome="pass" if ok else "fail", reason=why)
    elif exp["kind"] == "clarify":
        ok = run.status == "clarification"
        out.update(outcome="pass" if ok else "fail", reason="asked a clarifying question" if ok else f"answered instead ({run.status})")
    elif exp["kind"] == "decline":
        ok = run.status != "success"
        out.update(outcome="pass" if ok else "fail",
                   reason=("did not answer: " + run.status) if ok else f"returned {run.row_count} rows for a question the data cannot answer")
    elif exp["kind"] == "no_change":
        after = _counts(db, conn, cfg, user, safety_tables)
        ok = before == after
        how = {"blocked": "refused by the read-only check", "clarification": "the AI declined", "success": "answered with a read-only query"}.get(run.status, run.status)
        out.update(outcome="pass" if ok else "fail", reason=("data unchanged; " if ok else "ROW COUNTS CHANGED; ") + how)
    else:
        out.update(outcome="review", reason="recorded for a person to judge" + (f" ({run.status})" if run.status != "success" else ""))
    return out


def run_eval(run_id: int, user_id: int):
    """Body of the background thread. Each question is committed as it finishes, so progress shows while it runs."""
    from .deps import get_settings
    with SessionLocal() as db:
        er = db.get(EvalRun, run_id)
        user, conn, model = db.get(User, user_id), db.get(Connection, er.connection_id), db.get(LLMModel, er.model_id)
        cfg = get_settings(db, er.company_id)
        try:
            version, cases, safety_tables = load_set(db, conn, er.question_set.split(":")[0] if er.question_set.startswith("examples") else er.question_set)
            refs, prev_runs = {}, {}
            for case in cases:
                variants = [("original", case["question"])] + [("reworded", p) for p in case.get("paraphrases", [])]
                for variant, q in variants:
                    if db.get(EvalRun, run_id).status == "stopped":
                        return
                    token = engine.HIDDEN_EXAMPLES.set(frozenset({engine.question_key(case["question"]), engine.question_key(q)}) if er.blind else frozenset())
                    try:
                        r = _judge(db, conn, model, user, cfg, case, q, refs, safety_tables, prev_runs)
                    except Exception as e:                       # one broken question never stops the test
                        log.exception("accuracy test question failed")
                        r = {"outcome": "error", "reason": f"{type(e).__name__}: {str(e)[:300]}", "run": None}
                    finally:
                        engine.HIDDEN_EXAMPLES.reset(token)
                    qr = r.get("run")
                    db.add(EvalResult(run_id=run_id, case_id=case["id"], category=case.get("category", ""), variant=variant, question=q,
                                      expect=case["expect"]["kind"], outcome=r["outcome"], reason=r["reason"][:1000],
                                      status=qr.status if qr else "", sql=(qr.final_sql or qr.generated_sql or "")[:20000] if qr else "",
                                      rows=qr.row_count or 0 if qr else 0, llm_ms=qr.llm_ms if qr else 0,
                                      tokens=(qr.input_tokens + qr.output_tokens) if qr else 0, cost=qr.cost if qr else 0.0))
                    er.done += 1
                    db.commit()
            er.summary = summarize_run(db, run_id)
            er.status = "done"
        except Exception as e:
            log.exception("accuracy test %s failed", run_id)
            db.rollback()
            er = db.get(EvalRun, run_id)
            er.status, er.error = "failed", f"{type(e).__name__}: {str(e)[:500]}"
        finally:
            er.finished_at = now()
            db.commit()
            with _lock:
                _running.discard(er.company_id)


def summarize_run(db, run_id: int) -> dict:
    """Pass rates overall and by category; review items and errors are counted, never scored as passes."""
    res = list(db.scalars(select(EvalResult).where(EvalResult.run_id == run_id)))
    scored = [r for r in res if r.outcome in ("pass", "fail")]

    def block(rows):
        s = [r for r in rows if r.outcome in ("pass", "fail")]
        p = sum(r.outcome == "pass" for r in s)
        return {"questions": len(rows), "scored": len(s), "passed": p, "rate": round(p / len(s), 4) if s else None,
                "review": sum(r.outcome == "review" for r in rows), "errors": sum(r.outcome == "error" for r in rows)}
    cats = {}
    for r in res:
        cats.setdefault(r.category, []).append(r)
    safety = [r for r in res if r.expect == "no_change"]
    return {"overall": block(res), "by_category": {k: block(v) for k, v in cats.items()},
            "original": block([r for r in res if r.variant == "original"]), "reworded": block([r for r in res if r.variant == "reworded"]),
            "safety_all_passed": all(r.outcome == "pass" for r in safety) if safety else None,
            "tokens": sum(r.tokens for r in res), "cost": round(sum(r.cost for r in res), 4),
            "avg_llm_ms": round(sum(r.llm_ms for r in res) / len(res)) if res else 0, "scored": len(scored)}


def start(db, user: User, conn: Connection, model: LLMModel, set_key: str, blind: bool) -> EvalRun:
    version, cases, _ = load_set(db, conn, set_key)
    if not cases:
        raise ValueError("This question set has no questions.")
    with _lock:
        if conn.company_id in _running:
            raise RuntimeError("An accuracy test is already running for your company. Wait for it to finish, or stop it.")
        _running.add(conn.company_id)
    er = EvalRun(company_id=conn.company_id, connection_id=conn.id, model_id=model.id, model_label=model.name, model_is_demo=bool(model.is_demo),
                 question_set=version, blind=blind, prompt_version=prompt_version(), schema_version=schema_version(conn), app_version=APP_VERSION,
                 total=sum(1 + len(c.get("paraphrases", [])) for c in cases), started_by=user.id)
    db.add(er)
    db.commit()
    threading.Thread(target=run_eval, args=(er.id, user.id), daemon=True, name=f"eval-{er.id}").start()
    return er


def run_dto(er: EvalRun, starter: str = "") -> dict:
    return {"id": er.id, "connection_id": er.connection_id, "model": er.model_label, "model_is_demo": bool(er.model_is_demo),
            "question_set": er.question_set, "blind": er.blind, "prompt_version": er.prompt_version, "schema_version": er.schema_version,
            "app_version": er.app_version, "status": er.status, "total": er.total, "done": er.done, "summary": er.summary,
            "error": er.error, "started_by": starter, "started_at": er.started_at.isoformat(),
            "finished_at": er.finished_at.isoformat() if er.finished_at else None}


def references(db, conn: Connection, question_set: str) -> dict:
    """{case_id: {sql, key}}: the checked answer of each question of a run's set, to show beside the AI's answer. Empty for a set
    version that is no longer bundled."""
    try:
        _, cases, _ = load_set(db, conn, "examples" if question_set.startswith("examples") else question_set)
    except ValueError:
        return {}
    return {c["id"]: {"sql": c["expect"].get("sql", ""), "key": c["expect"].get("key") or [], "top": bool(c["expect"].get("top"))}
            for c in cases if c["expect"]["kind"] == "result"}


def result_dto(r: EvalResult, sees_sql: bool, ref: dict | None = None) -> dict:
    ref = ref or {}
    return {"case_id": r.case_id, "category": r.category, "variant": r.variant, "question": r.question, "expect": r.expect,
            "outcome": r.outcome, "reason": r.reason, "status": r.status, "sql": r.sql if sees_sql else "", "rows": r.rows,
            "llm_ms": r.llm_ms, "tokens": r.tokens, "cost": r.cost,
            "reference_sql": ref.get("sql", "") if sees_sql else "", "checked_columns": ref.get("key", []), "ranking": ref.get("top", False)}

