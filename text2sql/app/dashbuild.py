"""Building a dashboard from a description ("Product analysis and inventory turnover").

1. plan(): the AI proposes 6-12 questions - each with the data model, the visual and why - from the data models the person
   chose. It is given names and training only (tables and columns, approved measures, the questions already verified, the
   titles of business notes) - never data, like every other prompt (rule 1). Verified questions that fit are marked, and when
   the AI proposes little, the verified questions closest to the description are offered.
2. The person reviews the list (ticks, rewords, adds, removes).
3. build(): each question is answered for the person - with its verified SQL when it is a verified question (no AI call),
   otherwise through the normal ask pipeline (guard, data filters, masking) - in a chat called "Dashboard: <title>", so the
   answers are the person's own and can be used on a report. Answers not from verified SQL are shown "not yet verified" on
   the dashboard until someone confirms them.
"""
import json
import logging
import re

from sqlalchemy import select

from . import bi, bi_layout, engine, llm, retrieval
from .db import now
from .models import Connection, Conversation, QueryRun, TrainingItem

log = logging.getLogger(__name__)
PROMPT_VERSION = "dashboard-plan-2"
VISUALS = ("kpi", "trend", "bar", "donut", "map", "table", "graph")
MIN_ITEMS, MAX_ITEMS = 4, 12

SYSTEM = """You plan business dashboards. Given what a person wants to analyse and the data models they chose, propose the
questions a dashboard should answer - concrete, answerable from the listed tables, one figure or breakdown each - and how to show
each one. Prefer the verified questions when they fit (copy them word for word). Cover the headline figures first (as "kpi"),
then trends over time ("trend"), breakdowns and rankings ("bar"), shares of a total with few parts ("donut"), figures by country
("map", only when a country column exists), and detail lists ("table"). A data model that is a Neo4j graph (nodes and
relationships, queried in Cypher) is different: ask about connections, hierarchies and who or what is linked to what, in plain words
("Show the employees and the departments they work in"), and use "graph" for a question whose answer is the connected nodes
themselves, "table" or "bar" for counts and lists ("How many employees are in each department?"). Answer only with JSON:
{"title": "<dashboard title>", "questions": [{"question": "...", "data_model": "<one of the data model names>",
"visual": "kpi"|"trend"|"bar"|"donut"|"map"|"table"|"graph", "why": "<one short sentence>"}]}
Propose 6 to 10 questions. Do not invent tables or columns. Never include data values."""


def _model_text(db, conn: Connection, goal: str) -> tuple[str, list[str]]:
    """What the AI is told about one data model: names, approved definitions and verified questions - no data."""
    from . import graph, measures
    lines = [f"## Data model: {conn.name}" + (f" ({conn.industry})" if conn.industry else "")]
    if conn.description:
        lines.append(conn.description[:300])
    tables = {id(t): t for t in graph.tables_of(conn).values()}.values()
    for t in list(tables)[:60]:
        cols = ", ".join(c["name"] for c in t["columns"][:40])
        lines.append(f"- {t['name']}: {cols}")
    ms = measures.approved(db, [conn.id])
    if ms:
        lines.append("Approved measures: " + "; ".join(f"{m.get('name')}" + (f" - {str(m.get('description'))[:120]}" if m.get("description") else "")
                                                       for m in ms[:30]))
    notes = list(db.scalars(select(TrainingItem.title).where(TrainingItem.connection_id == conn.id, TrainingItem.kind == "documentation",
                                                             TrainingItem.status == "approved")))
    if notes:
        lines.append("Business notes: " + "; ".join(n for n in notes[:30] if n))
    verified = [p.question for p in engine._approved(db, conn.id, "sql_pair") if p.question]
    close = retrieval.top(goal, verified, lambda q: q, 25) or verified[:25]
    if close:
        lines.append("Verified questions (copy these when they fit):")
        lines += [f"  * {q}" for q in close]
    return "\n".join(lines), verified


def _visual_of(question: str) -> str:
    q = question.lower()
    if re.search(r"\b(graph|network|connected to|connections?|relationships?|reports? to|hierarchy|who knows)\b", q):
        return "graph"
    if re.search(r"\b(month|monthly|week|weekly|trend|over time|by year|per year|daily|quarter)", q):
        return "trend"
    if re.search(r"\b(top \d+|which|list|overdue|over their|above)\b", q):
        return "table"
    if re.search(r"\bby\b", q):
        return "bar"
    return "kpi"


def plan(db, user, goal: str, conns: list[Connection], model) -> dict:
    """Proposed questions for the person to review: [{question, connection_id, data_model, visual, why, verified}]."""
    texts, verified = [], {}
    for c in conns:
        text, qs = _model_text(db, c, goal)
        texts.append(text)
        for q in qs:
            verified[(c.id, engine.question_key(q))] = q
    by_name = {c.name.lower(): c for c in conns}
    user_msg = f"## What the person wants to analyse\n{goal.strip()[:600]}\n\n" + "\n\n".join(texts)
    items, title, problem, usage = [], "", "", {}
    try:
        res = llm.complete(model, SYSTEM, user_msg)
        usage = {"input_tokens": res.input_tokens, "output_tokens": res.output_tokens,
                 "cost": (res.input_tokens * model.price_in + res.output_tokens * model.price_out) / 1_000_000}
        raw = _json(res.text)
        title = str(raw.get("title") or "")[:120]
        for it in raw.get("questions") or []:
            if not isinstance(it, dict) or not isinstance(it.get("question"), str):
                continue
            q = " ".join(it["question"].split())[:300]
            conn = by_name.get(str(it.get("data_model", "")).lower()) or (conns[0] if len(conns) == 1 else None)
            if not q or conn is None:
                continue
            items.append({"question": q, "connection_id": conn.id, "data_model": conn.name,
                          "visual": it.get("visual") if it.get("visual") in VISUALS else _visual_of(q),
                          "why": str(it.get("why") or "")[:200]})
    except Exception as e:                    # no model, a refusal, unreadable JSON: still offer the verified questions
        log.warning("dashboard plan failed: %s", e)
        problem = "The AI model could not propose questions, so the closest verified questions are offered instead."
    if not items and not problem:
        problem = "The AI model gave no usable questions, so the closest verified questions are offered instead."
    seen = set()
    out = []
    for it in items:
        key = (it["connection_id"], engine.question_key(it["question"]))
        if key in seen:
            continue
        seen.add(key)
        it["verified"] = key in verified
        if it["verified"]:
            it["question"] = verified[key]
        out.append(it)
    if len(out) < MIN_ITEMS:                  # top up with the verified questions closest to the description
        for c in conns:
            qs = [q for (cid, _), q in verified.items() if cid == c.id]
            for q in retrieval.top(goal, qs, lambda x: x, MAX_ITEMS):
                key = (c.id, engine.question_key(q))
                if key not in seen and len(out) < MAX_ITEMS:
                    seen.add(key)
                    out.append({"question": q, "connection_id": c.id, "data_model": c.name, "visual": _visual_of(q),
                                "why": "A verified question close to what you described.", "verified": True})
    return {"title": title or goal.strip()[:80], "items": out[:MAX_ITEMS], "problem": problem, "usage": usage,
            "prompt_version": PROMPT_VERSION}


def _json(text: str) -> dict:
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    m = re.search(r"\{.*\}", text, re.S)
    try:
        return json.loads(m.group(0)) if m else {}
    except ValueError:
        return {}


def build(db, user, items: list[dict], conns: dict, model, cfg: dict, title: str) -> tuple[list[str], list[dict]]:
    """Answer each reviewed question for the person. Returns ([(result id, chosen visual)] of the answers that ran, problems)."""
    chats, ids, problems = {}, [], []
    for it in items[:MAX_ITEMS]:
        conn = conns.get(it.get("connection_id"))
        q = " ".join(str(it.get("question") or "").split())[:500]
        if conn is None or not q:
            continue
        if conn.id not in chats:
            conv = Conversation(user_id=user.id, connection_id=conn.id, title=f"Dashboard: {title}"[:80])
            db.add(conv)
            db.flush()
            chats[conn.id] = conv
        conv = chats[conn.id]
        example = next((p for p in engine._approved(db, conn.id, "sql_pair") if engine.question_key(p.question) == engine.question_key(q) and p.sql), None)
        run = QueryRun(conversation_id=conv.id, user_id=user.id, connection_id=conn.id, model_id=model.id if model else None,
                       company_id=conn.company_id, model_label=model.name if model else "", question=q, attempts=0,
                       input_tokens=0, output_tokens=0, llm_ms=0, cost=0.0)
        try:
            if example is not None:                       # a verified question: its verified SQL, no AI call
                res = engine.run_sql(db, conn, example.sql, cfg, user)
                run.generated_sql = run.final_sql = example.sql
                run.explanation, run.attempts = "Answered with the verified SQL of this question.", 1
                engine._finish(run, res, cfg, None)
            else:
                prompt = engine.generate(db, run, conn, model, [], {**cfg, "predictive_enabled": False})
                if prompt:
                    engine.execute(db, run, conn, cfg, model, prompt, user=user)
        except Exception as e:                            # one question failing never stops the others
            run.status, run.error = "error", str(e)[:500]
        db.add(run)
        db.flush()
        run.context = {**(run.context or {}), "source": engine.answer_source(db, conn, run)}
        if run.status == "success":
            ids.append((f"r{run.id}", it.get("visual")))
        else:
            problems.append({"question": q, "message": run.error or (run.explanation if run.status == "clarification" else "") or "No answer."})
        conv.updated_at = now()
    return ids, problems


def verified_sql(db, conn: Connection, sql: str) -> bool:
    """Is this the SQL of a verified example of the data model? (A dashboard part from other SQL is "not yet verified".)"""
    key = engine._sql_key(sql, conn.db_type)
    return any(p.sql and engine._sql_key(p.sql, conn.db_type) == key for p in engine._approved(db, conn.id, "sql_pair"))


def visuals_for(contracts: dict, wanted: dict) -> dict:
    """{result_id: visual} the person chose, checked against what each answer can show (a trend needs a time column, a donut
    an amount that adds up). Unknown or impossible choices fall back to what the layout would pick."""
    out = {}
    for rid, v in wanted.items():
        k = contracts.get(rid)
        if not k or v not in VISUALS:
            continue
        has_time = any(c["semantic_type"] == "time" for c in k["columns"])
        if v == "trend" and not has_time:
            continue
        if v == "map" and not bi_layout.country_column(k):
            continue
        if v == "graph" and not k.get("graph"):
            continue                                       # only an answer that returned nodes and relationships can be drawn as one
        out[rid] = v
    return out


__all__ = ["plan", "build", "verified_sql", "visuals_for", "VISUALS", "bi"]
