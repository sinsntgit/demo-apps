"""Accuracy tests (app/evaluation.py): stewards and admins run a question set against an AI model on a data model and read
the results. Every lookup checks the company; starting and stopping are audited."""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import evaluation
from ..db import get_db
from ..deps import audit, get_connection, sees_sql, steward_up
from ..models import EvalResult, EvalRun, User
from .chat import _pick_model

router = APIRouter(prefix="/api/eval", tags=["evaluation"])


class StartIn(BaseModel):
    connection_id: int
    model_id: int | None = None
    question_set: str
    blind: bool = True


def _run(db: Session, user: User, run_id: int) -> EvalRun:
    er = db.get(EvalRun, run_id)
    if not er or er.company_id != user.company_id:
        raise HTTPException(404, "Not found")
    return er


@router.get("/sets")
def sets(connection_id: int, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    conn = get_connection(db, user, connection_id)
    if conn.db_type == "combined":
        return []
    return evaluation.sets_for(db, conn)


@router.post("/runs")
def start(body: StartIn, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    conn = get_connection(db, user, body.connection_id)
    if conn.db_type == "combined":
        raise HTTPException(400, "Accuracy tests are available for single data models.")
    model = _pick_model(db, user, body.model_id)
    try:
        er = evaluation.start(db, user, conn, model, body.question_set, body.blind)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    audit(db, request, user, "eval.started", conn.name, f"test #{er.id}: {er.question_set} · {model.name} · {'blind' if er.blind else 'examples visible'}")
    db.commit()
    return evaluation.run_dto(er, user.name or user.email)


@router.get("/runs")
def runs(connection_id: int | None = None, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    stmt = select(EvalRun).where(EvalRun.company_id == user.company_id)
    if connection_id:
        stmt = stmt.where(EvalRun.connection_id == connection_id)
    names = {u.id: u.name or u.email for u in db.scalars(select(User).where(User.company_id == user.company_id))}
    return [evaluation.run_dto(r, names.get(r.started_by, "")) for r in db.scalars(stmt.order_by(EvalRun.id.desc()).limit(50))]


@router.get("/runs/{run_id}")
def run(run_id: int, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    er = _run(db, user, run_id)
    starter = db.get(User, er.started_by) if er.started_by else None
    results = db.scalars(select(EvalResult).where(EvalResult.run_id == er.id).order_by(EvalResult.id))
    from ..models import Connection
    refs = evaluation.references(db, db.get(Connection, er.connection_id), er.question_set)
    return {**evaluation.run_dto(er, (starter.name or starter.email) if starter else ""),
            "summary": er.summary or (evaluation.summarize_run(db, er.id) if er.done else None),
            "results": [evaluation.result_dto(r, sees_sql(user), refs.get(r.case_id)) for r in results]}


@router.post("/runs/{run_id}/stop")
def stop(run_id: int, request: Request, user: User = Depends(steward_up), db: Session = Depends(get_db)):
    er = _run(db, user, run_id)
    if er.status == "running":
        er.status = "stopped"
        audit(db, request, user, "eval.stopped", "", f"test #{er.id} after {er.done} of {er.total}")
        db.commit()
    return {"ok": True}
