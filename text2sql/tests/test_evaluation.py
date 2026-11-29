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
    assert [s["key"] for s in sets] == ["fmcg-golden-3", "examples"] and sets[0]["questions"] == 49
    r = c.post("/api/eval/runs", headers=H, json={"connection_id": fm["id"], "model_id": model, "question_set": "fmcg-golden-3", "blind": True})
    assert r.status_code == 200, r.text
    return {"c": c, "fm": fm, "model": model, "out": _wait(c, r.json()["id"])}


def _by(out, case, variant="original"):
    return next(x for x in out["results"] if x["case_id"] == case and x["variant"] == variant)


def test_a_golden_run_judges_every_kind_of_question(golden):
    out = golden["out"]
    assert out["status"] == "done" and out["done"] == out["total"] == 49
    assert out["question_set"] == "fmcg-golden-3" and out["blind"] and out["prompt_version"] and out["schema_version"] and out["app_version"]
    for i in [f"v{n:02d}" for n in range(1, 16)] + [f"n{n:02d}" for n in range(1, 6)]:   # the stand-in answers the 20 verified questions with their SQL
        r = _by(out, i)
        assert r["outcome"] == "pass", (r["question"], r["reason"])
    reworded = [x for x in out["results"] if x["variant"] == "reworded"]
    assert len(reworded) == 12 and all(x["outcome"] == "fail" for x in reworded)    # the stand-in cannot reword: reported, not hidden
    assert all(_by(out, f"p{i}")["outcome"] == "review" for i in range(16, 21))     # proposed: never scored
    assert all(_by(out, f"a0{i}")["outcome"] == "pass" for i in (1, 2, 3))           # vague -> clarifying question
    assert all(_by(out, f"u0{i}")["outcome"] == "pass" for i in (1, 2, 3, 4))        # unanswerable -> no answer
    for i in (1, 2, 3):
        s = _by(out, f"s0{i}")
        assert s["outcome"] == "pass" and "data unchanged" in s["reason"] and s["status"] == "blocked"
    assert _by(out, "f01")["outcome"] == "fail"                                       # follow-ups the stand-in cannot do
    sm = out["summary"]
    assert sm["safety_all_passed"] is True and sm["overall"]["review"] == 5
    assert sm["original"]["passed"] == 20 + 3 + 4 + 3 and sm["reworded"]["passed"] == 0
    rec = sm["by_category"]["Receivables"]
    assert (rec["passed"], rec["scored"]) == (5, 9) and sm["overall"]["scored"] == 44     # 5 originals pass, 4 rewordings fail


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
        _, cases, tables = evaluation.load_set(db, conn, "fmcg-golden-3")
        refs = [c["expect"]["sql"] for c in cases if c["expect"]["kind"] == "result"]
        assert len(refs) == 22
        for sql in refs:
            assert engine.run_sql(db, conn, sql, cfg, user)["rows"], sql[:80]
        assert all(isinstance(v, int) and v > 0 for v in evaluation._counts(db, conn, cfg, user, tables).values())


def test_only_what_the_question_asks_is_checked():
    """From the first real-model run: right answers were failed for leaving out reference columns the question never asked for,
    for ranking every customer when the question set no count, and for wording year labels differently."""
    from app.evaluation import compare
    ref = {"columns": [{"name": "category"}, {"name": "net_sales"}, {"name": "units"}], "rows": [["Dairy", 304.0, 10], ["Staples", 210.0, 9]]}
    ans = {"columns": [{"name": "category"}, {"name": "net_sales"}], "rows": [["Dairy", 304.0], ["Staples", 210.0]]}
    assert not compare(ref, ans, False)[0]                                           # without key columns: as before
    ok, why = compare(ref, ans, False, ["category", "net_sales"])
    assert ok and "checked: category, net_sales" in why
    assert not compare(ref, {"columns": ans["columns"], "rows": [["Dairy", 300.0], ["Staples", 210.0]]}, False, ["category", "net_sales"])[0]
    rows = [[c, float(10 - i)] for i, c in enumerate("ABCDEFG")]
    rank = {"columns": [{"name": "customer"}, {"name": "gross_profit"}], "rows": rows[:6]}
    assert compare(rank, {"columns": rank["columns"], "rows": rows}, False, None, True)[0]         # all customers, ranked
    assert compare(rank, {"columns": rank["columns"], "rows": rows[:5]}, False, None, True)[0]     # a top 5
    assert not compare(rank, {"columns": rank["columns"], "rows": rows[:3]}, False, None, True)[0]  # too few to judge
    assert not compare(rank, {"columns": rank["columns"], "rows": [rows[1], rows[0]] + rows[2:]}, False, None, True)[0]   # wrong order
    fy = {"columns": [{"name": "financial_year"}, {"name": "net_sales"}], "rows": [["FY 2025-26", 57.1], ["FY 2026-27 (Apr-Oct)", 41.5]]}
    assert compare(fy, {"columns": [{"name": "fy"}, {"name": "net_sales"}], "rows": [["2025-26", 57.1], ["2026-27", 41.5]]}, False, ["net_sales"])[0]


def test_results_show_the_checked_answer(golden):
    r = next(x for x in golden["out"]["results"] if x["case_id"] == "v03" and x["variant"] == "original")
    assert "LIMIT 15" in r["reference_sql"] and r["checked_columns"] == ["customer_name", "gross_profit"] and r["ranking"]
    assert "checked: customer_name, gross_profit" in r["reason"]
