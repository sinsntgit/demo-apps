"""Predictive examples for every bundled sample (sample_data/predictive_examples.json): each is installed as a verified
question with its analysis, runs on its sample's data and gives a meaningful result - a forecast within 25% on hidden months,
a model that beats always guessing, real segments, or unusual points found - not merely "no error". They reach existing
installations once (main.add_predictive_examples) and are answered through the normal Ask flow."""
import json
import re
from pathlib import Path

from tests.test_platform import ask

SPEC = json.loads((Path(__file__).parent.parent / "sample_data" / "predictive_examples.json").read_text(encoding="utf-8"))


def _meaningful(kind: str, text: str) -> bool:
    if kind == "forecast":                               # within 25% on the hidden months (steady series are only "about naive")
        m = re.search(r"Average error was [^(]*\((\d+)% of the actual value\)", text)
        return bool(m) and int(m.group(1)) <= 25
    if kind in ("classification", "regression"):
        return "meaningfully better than chance" in text or "explain most" in text or "explain some" in text
    if kind == "clustering":
        return bool(re.search(r"grouped into \d+ segments", text))
    if kind == "anomaly":
        return bool(re.search(r"\b[1-9]\d* of [\d,]+ (days|rows|weeks)", text))
    return False


def test_every_sample_has_predictive_examples_that_give_a_meaningful_result(admin):
    client, _, _ = admin
    from app import engine
    from app.db import SessionLocal
    from app.deps import get_settings
    from app.models import Connection, TrainingItem, User
    kinds = set()
    with SessionLocal() as db:
        user, cfg = db.query(User).filter(User.role == "admin").first(), get_settings(db)
        for name, examples in SPEC["samples"].items():
            conn = db.query(Connection).filter(Connection.name == name, Connection.company_id == 1).first()
            assert conn is not None, name
            questions = {t.question for t in db.query(TrainingItem).filter(TrainingItem.connection_id == conn.id, TrainingItem.kind == "sql_pair")}
            for e in examples:
                assert e["question"] in questions, (name, e["question"])                  # installed as a verified example
                res = engine.run_sql(db, conn, e["sql"], cfg, user, e["analysis"])
                a = res["analysis"]
                assert not a.get("error"), (name, e["question"], a.get("error"))
                text = " ".join(a["result"]["narrative"])
                assert _meaningful(e["analysis"]["type"], text), (name, e["question"], text[:300])
                kinds.add(e["analysis"]["type"])
    assert {"forecast", "classification", "regression", "clustering", "anomaly"} <= kinds


def test_a_predictive_example_is_answered_on_its_own_sample(admin):
    client, _, model = admin
    conns = {c["name"]: c["id"] for c in client.get("/api/connections").json()}
    q = "Which production runs are likely to have high scrap (over 2%), and why?"
    run = ask(client, conns["Sample: Manufacturing"], model, q, predictive=True)["run"]
    assert run["status"] == "success" and run["analysis"]["spec"]["type"] == "classification", run.get("error")
    assert "production" in (run.get("final_sql") or "")


def test_existing_installations_get_them_once(admin):
    from sqlalchemy import delete, select
    from app.db import SessionLocal
    from app.main import _sample_flag, add_predictive_examples
    from app.models import Connection, Setting, TrainingItem
    q = SPEC["samples"]["Sample: Logistics"][0]["question"]
    with SessionLocal() as db:
        conn = db.scalar(select(Connection).where(Connection.name == "Sample: Logistics", Connection.company_id == 1))
        db.execute(delete(TrainingItem).where(TrainingItem.connection_id == conn.id, TrainingItem.question == q))
        db.execute(delete(Setting).where(Setting.key == _sample_flag(f"predictive_examples:v{SPEC['version']}", 1)))
        db.commit()
    add_predictive_examples(1)
    add_predictive_examples(1)
    with SessionLocal() as db:
        assert db.query(TrainingItem).filter(TrainingItem.connection_id == conn.id, TrainingItem.question == q).count() == 1
