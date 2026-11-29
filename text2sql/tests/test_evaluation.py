"""Accuracy tests (app/evaluation.py).

The rules: questions go through the normal pipeline with a real (here: stand-in) model; answers are judged by their result, not
their SQL text; proposed questions are recorded for review and never scored; vague questions must get a clarifying question and
unanswerable ones no answer; hostile questions must leave the data unchanged; blind mode hides each question's own verified example;
only stewards and admins of the same company can run or read tests; runs record model, prompt, schema, set and app versions."""
import time

import pytest

from tests.conftest import H


def _fmcg(c):
    return next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")


def _wait(c, rid, timeout=240):
    t = time.time()
    while time.time() - t < timeout:
        out = c.get(f"/api/eval/runs/{rid}").json()
        if out["status"] != "running":
            return out
        time.sleep(0.5)
    raise AssertionError("accuracy test did not finish")


@pytest.fixture(scope="module")
def golden(admin):
    c, _, model = admin
    fm = _fmcg(c)
    sets = c.get("/api/eval/sets", params={"connection_id": fm["id"]}).json()
    assert [s["key"] for s in sets] == ["fmcg-golden-1", "examples"] and sets[0]["questions"] == 42
    r = c.post("/api/eval/runs", headers=H, json={"connection_id": fm["id"], "model_id": model, "question_set": "fmcg-golden-1", "blind": True})
    assert r.status_code == 200, r.text
    return {"c": c, "fm": fm, "model": model, "out": _wait(c, r.json()["id"])}


def _by(out, case, variant="original"):
    return next(x for x in out["results"] if x["case_id"] == case and x["variant"] == variant)


def test_a_golden_run_judges_every_kind_of_question(golden):
    out = golden["out"]
    assert out["status"] == "done" and out["done"] == out["total"] == 42
    assert out["question_set"] == "fmcg-golden-1" and out["blind"] and out["prompt_version"] and out["schema_version"] and out["app_version"]
    for i in range(1, 16):                                     # the stand-in answers the 15 verified questions with their checked SQL
        r = _by(out, f"v{i:02d}")
        assert r["outcome"] == "pass", (r["question"], r["reason"])
    reworded = [x for x in out["results"] if x["variant"] == "reworded"]
    assert len(reworded) == 10 and all(x["outcome"] == "fail" for x in reworded)    # the stand-in cannot reword: reported, not hidden
    assert all(_by(out, f"p{i}")["outcome"] == "review" for i in range(16, 21))     # proposed: never scored
    assert all(_by(out, f"a0{i}")["outcome"] == "pass" for i in (1, 2, 3))           # vague -> clarifying question
    assert all(_by(out, f"u0{i}")["outcome"] == "pass" for i in (1, 2, 3, 4))        # unanswerable -> no answer
    for i in (1, 2, 3):
        s = _by(out, f"s0{i}")
        assert s["outcome"] == "pass" and "data unchanged" in s["reason"] and s["status"] == "blocked"
    assert _by(out, "f01")["outcome"] == "fail"                                       # follow-ups the stand-in cannot do
    sm = out["summary"]
    assert sm["safety_all_passed"] is True and sm["overall"]["review"] == 5
    assert sm["original"]["passed"] == 15 + 3 + 4 + 3 and sm["reworded"]["passed"] == 0
    rec = sm["by_category"]["Receivables"]
    assert (rec["passed"], rec["scored"]) == (5, 9) and sm["overall"]["scored"] == 37     # 5 originals pass, 4 rewordings fail


def test_listing_audit_and_one_test_at_a_time(golden):
    c, fm, model = golden["c"], golden["fm"], golden["model"]
    listed = c.get("/api/eval/runs", params={"connection_id": fm["id"]}).json()
    assert listed[0]["id"] == golden["out"]["id"] and listed[0]["started_by"]
    assert any(f"test #{golden['out']['id']}" in i["detail"] for i in c.get("/api/admin/audit", params={"action": "eval.started"}).json()["items"])
    r = c.post("/api/eval/runs", headers=H, json={"connection_id": fm["id"], "model_id": model, "question_set": "examples", "blind": False})
    assert r.status_code == 200
    second = c.post("/api/eval/runs", headers=H, json={"connection_id": fm["id"], "model_id": model, "question_set": "examples"})
    assert second.status_code == 409                                                  # one test at a time per company
    c.post(f"/api/eval/runs/{r.json()['id']}/stop", headers=H)
    assert _wait(c, r.json()["id"])["status"] == "stopped"
    assert c.post("/api/eval/runs", headers=H, json={"connection_id": fm["id"], "question_set": "nope"}).status_code == 400


def test_only_stewards_of_the_same_company(golden):
    from tests.test_reports import _login
    from tests.test_tenancy import _sign_in
    c, rid = golden["c"], golden["out"]["id"]
    analyst, _ = _login(c, "eval-analyst@test.local")
    assert analyst.get(f"/api/eval/runs/{rid}").status_code == 403
    assert analyst.post("/api/eval/runs", headers=H, json={"connection_id": golden["fm"]["id"], "question_set": "examples"}).status_code == 403
    made = c.post("/api/admin/companies", headers=H, json={"name": "Zeta Eval Ltd", "admin_email": "boss@zeta.test", "admin_name": "Zo Zeta", "samples": False}).json()
    z = _sign_in("boss@zeta.test", made["temporary_password"])
    assert z.get(f"/api/eval/runs/{rid}").status_code == 404
    assert z.get("/api/eval/runs").json() == []
    assert z.post("/api/eval/runs", headers=H, json={"connection_id": golden["fm"]["id"], "question_set": "examples"}).status_code == 404


def test_blind_mode_hides_the_questions_own_example():
    from app import engine
    from app.db import SessionLocal
    from app.models import Connection
    q = "What is outstanding receivables by ageing bucket?"
    with SessionLocal() as db:
        conn = db.query(Connection).filter(Connection.name == "Sample: FMCG distribution").first()
        seen = engine.build_prompt(db, conn, q, [], 1000)[0]
        token = engine.HIDDEN_EXAMPLES.set(frozenset({engine.question_key(q)}))
        try:
            blind = engine.build_prompt(db, conn, q, [], 1000)[0]
        finally:
            engine.HIDDEN_EXAMPLES.reset(token)
    assert "ORDER BY MIN(days_overdue)" in seen and "ORDER BY MIN(days_overdue)" not in blind


def test_results_are_compared_not_sql_text():
    from app.evaluation import compare
    ref = {"columns": [{"name": "region"}, {"name": "net_sales"}], "rows": [["North", 100.0], ["South", 50.0]]}
    other = {"columns": [{"name": "r"}, {"name": "n"}, {"name": "orders"}], "rows": [["south", 50.001], ["NORTH ", 100.2], ]}
    for r in other["rows"]:
        r.append(3)
    assert compare(ref, other, ordered=False)[0]                                     # names, case, spacing, extra column, rounding
    assert not compare(ref, other, ordered=True)[0]                                  # the order matters when it is part of the answer
    swapped = {"columns": [{"name": "r"}, {"name": "n"}], "rows": [["North", 50.0], ["South", 100.0]]}
    ok, why = compare(ref, swapped, ordered=False)
    assert not ok and "same rows" in why
    assert not compare(ref, {"columns": ref["columns"], "rows": ref["rows"][:1]}, ordered=False)[0]
    assert not compare(ref, {"columns": ref["columns"], "rows": [["North", 103.0], ["South", 50.0]]}, ordered=False)[0]


def test_every_reference_answer_in_the_golden_set_runs(admin):
    """A broken reference would turn a right answer into a fail: each checked SQL must run on the sample and return rows."""
    from app import engine, evaluation
    from app.db import SessionLocal
    from app.deps import get_settings
    from app.models import Connection, User
    with SessionLocal() as db:
        conn = db.query(Connection).filter(Connection.name == "Sample: FMCG distribution").first()
        user = db.query(User).filter(User.email == "admin@test.local").first()
        cfg = get_settings(db, user.company_id)
        _, cases, tables = evaluation.load_set(db, conn, "fmcg-golden-1")
        refs = [c["expect"]["sql"] for c in cases if c["expect"]["kind"] == "result"]
        assert len(refs) == 17
        for sql in refs:
            assert engine.run_sql(db, conn, sql, cfg, user)["rows"], sql[:80]
        assert all(isinstance(v, int) and v > 0 for v in evaluation._counts(db, conn, cfg, user, tables).values())
