"""Bundled Neo4j demo graphs (sample_data/neo4j/*_questions.json).

A question file lists the Cypher that answers each question and, for predictive ones, the analysis AskData runs on the rows. When a
Neo4j data model whose schema holds the labels a file needs is synced, the file's questions become verified examples of that data
model and - for files with a "chat_title" - a chat of the person who synced it, with every question already answered (forecast,
churn, drivers, spend, segments, anomalies, graphs). Done once per data model and file; nothing is sent to an AI model and nothing
is written to the graph. Questions that cannot run (a row-filtered steward, a graph that was not loaded) are skipped and said so."""
import json
import logging
import threading

from sqlalchemy import select

from . import config
from .models import Connection, Conversation, QueryRun, Setting, TrainingItem

log = logging.getLogger("askdata.graphdemo")


def specs() -> list[dict]:
    out = []
    for p in sorted((config.BASE_DIR / "sample_data" / "neo4j").glob("*_questions.json")):
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        s["key"] = p.stem
        out.append(s)
    return out


def matching(conn: Connection) -> dict | None:
    """The bundled demo whose labels this Neo4j data model has, or None."""
    if conn.db_type != "neo4j":
        return None
    have = {t["name"] for t in (conn.schema_json or {}).get("tables", [])}
    return next((s for s in specs() if set(s["needs_labels"]) <= have), None)


def install_docs(db, conn: Connection, spec: dict, user) -> int:
    """The demo's documentation notes (Training → Documentation), once per data model and file, never over a note of the same title."""
    flag = f"graph_demo_docs:{spec['key']}:{conn.id}"
    docs = spec.get("documentation") or []
    if not docs or db.get(Setting, flag):
        return 0
    have = {(t.title or "").strip().lower() for t in db.scalars(select(TrainingItem).where(
        TrainingItem.connection_id == conn.id, TrainingItem.kind == "documentation"))}
    added = 0
    for d in docs:
        if d["title"].strip().lower() not in have:
            db.add(TrainingItem(connection_id=conn.id, kind="documentation", title=d["title"], content=d["content"], source="import",
                                status="approved", created_by=user.id))
            added += 1
    db.add(Setting(key=flag, value={"v": True, "added": added}))
    return added


def install(db, conn: Connection, user) -> str:
    """Verified examples and the demo chat for a synced Neo4j data model; returns a short note ('' when nothing applies)."""
    spec = matching(conn)
    if spec is None:
        return ""
    install_docs(db, conn, spec, user)
    if not spec.get("chat_title"):
        return ""
    from . import engine
    from .deps import get_settings
    from .routers.analytics import SAMPLE_LABEL
    flag = f"graph_demo:{spec['key']}:{conn.id}"
    if db.get(Setting, flag):
        return ""
    cfg = get_settings(db, conn.company_id)
    have = {(t.question or "").strip().lower() for t in db.scalars(select(TrainingItem).where(
        TrainingItem.connection_id == conn.id, TrainingItem.kind == "sql_pair"))}
    # Run every question first, writing nothing: the statistics take seconds, and an open write would hold SQLite's lock for all of them.
    answered, skipped = [], []
    for q in spec["questions"]:
        try:
            answered.append((q, engine.run_sql(db, conn, q["cypher"], cfg, user, spec=q.get("analysis"))))
        except Exception as e:                                  # not loaded, or this person has row filters: skip, never fail the sync
            skipped.append(f"{q['question']} ({e})")
    done = len(answered)
    if done == 0:
        db.rollback()
        log.warning("The graph demo chat was not made for %s: %s", conn.name, "; ".join(skipped)[:300])
        return ""
    for q in spec["questions"]:
        if q["question"].strip().lower() not in have:
            db.add(TrainingItem(connection_id=conn.id, kind="sql_pair", question=q["question"], sql=q["cypher"], source="import",
                                content=json.dumps(q["analysis"]) if q.get("analysis") else "", created_by=user.id))
    db.flush()
    conv = Conversation(user_id=user.id, connection_id=conn.id, title=spec["chat_title"])
    db.add(conv)
    db.flush()
    for q, res in answered:
        analysis = q.get("analysis")
        run = QueryRun(conversation_id=conv.id, user_id=user.id, connection_id=conn.id, company_id=conn.company_id, model_label=SAMPLE_LABEL,
                       question=q["question"], generated_sql=q["cypher"], final_sql=q["cypher"], attempts=1,
                       explanation="Answered with the demo's verified Cypher." + (" The statistics ran on the rows it returns." if analysis else ""))
        engine._finish(run, res, cfg, None)
        if analysis and res.get("analysis"):                     # run_sql already ran the statistics on the full rows
            run._live_analysis = res["analysis"]
            run.analysis = res["analysis"] if cfg["store_results"] else {"spec": analysis}
        db.add(run)
        db.flush()
        run.context = {**(run.context or {}), "source": engine.answer_source(db, conn, run)}
    db.add(Setting(key=flag, value={"v": True, "answered": done, "skipped": skipped[:5]}))
    return f"Added the demo chat “{spec['chat_title']}” with {done} answered questions."


_running: set = set()
_lock = threading.Lock()


def start(db, conn: Connection, user) -> str:
    """After a schema sync: prepare the demo chat in the background (the statistics take a few seconds, the sync should not wait for them).
    Returns the sentence for the person ('' when no demo applies or it was already made)."""
    spec = matching(conn)
    if spec is None or not spec.get("chat_title"):
        return ""
    key = f"graph_demo:{spec['key']}:{conn.id}"
    with _lock:
        if key in _running or (db.get(Setting, key) and (db.get(Setting, f"graph_demo_docs:{spec['key']}:{conn.id}") or not spec.get("documentation"))):
            return ""
        _running.add(key)
    threading.Thread(target=_work, args=(key, conn.id, user.id), daemon=True, name="graph-demo").start()
    return f"The demo chat “{spec['chat_title']}” is being prepared - it appears under Ask in a few seconds."


def _work(key: str, conn_id: int, user_id: int):
    from .db import SessionLocal
    from .models import User
    try:
        with SessionLocal() as db:
            conn, user = db.get(Connection, conn_id), db.get(User, user_id)
            if conn is not None and user is not None:
                install(db, conn, user)
                db.commit()
    except Exception:
        log.exception("The graph demo chat could not be made")
    finally:
        with _lock:
            _running.discard(key)
