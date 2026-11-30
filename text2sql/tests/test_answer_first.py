"""Answer first (part E): every successful answer says in words how it was calculated - the period, the conditions asked for
(chips) and those inside the calculation, how fresh the data is, data filters, definitions and exclusions used, where the answer
came from, its number. Read from the stored SQL; results-only people get the words, never SQL."""
from tests.conftest import H
from tests.test_platform import ask

SQL = """WITH sales AS (
  SELECT i.invoice_date AS sale_date, i.customer_id, l.net_amount FROM invoice_lines l JOIN invoices i ON i.invoice_no = l.invoice_no
  WHERE i.status = 'Issued')
SELECT c.region, ROUND(SUM(s.net_amount), 2) AS net_sales FROM sales s JOIN customers c ON c.customer_id = s.customer_id
WHERE s.sale_date >= '2026-04-01' AND s.sale_date < '2026-11-01' AND c.channel IN ('Modern Trade', 'E-commerce') AND (c.city = 'Pune' OR c.city <> 'x')
GROUP BY 1"""


def _fm(c):
    return next(x for x in c.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")


def test_an_answer_says_how_it_was_calculated(admin):
    c, _, model = admin
    run = ask(c, _fm(c)["id"], model, "What is net sales by region?")["run"]
    run = c.post(f"/api/chat/runs/{run['id']}/execute", headers=H, json={"sql": SQL}).json()
    calc = run["calculation"]
    assert calc["run_id"] == run["id"] and calc["data_model"] == "Sample: FMCG distribution" and calc["illustrative"]
    assert calc["period"] == {"start": "2026-04-01", "end": "2026-10-31", "source": "query filter"}     # 'before 1 Nov' ends on 31 Oct
    texts = [x["text"] for x in calc["asked"]]
    assert "channel is one of Modern Trade, E-commerce" in texts and "sale date from 2026-04-01" in texts
    assert any(x.get("sql") for x in calc["asked"])                                  # the OR condition, shown as SQL to SQL users
    assert [x["text"] for x in calc["definition"]] == ["status is Issued"]           # inside the calculation, not a chip
    assert calc["freshness"]["kind"] == "files" and calc["source"]["kind"] == "edited"
    assert any(m["name"] == "Net sales" for m in calc["measures"]) and any(x["measure"] == "Net sales" for x in calc["exclusions"])


def test_results_only_people_get_words_not_sql(admin):
    from tests.test_reports import _login
    c, _, model = admin
    fm = _fm(c)
    r, uid = _login(c, "answer-first-results@test.local")
    row = next(u for u in c.get("/api/admin/users").json() if u["id"] == uid)
    c.put(f"/api/admin/users/{uid}", headers=H, json={**row, "show_sql": False})
    run = ask(r, fm["id"], model, "What is net sales by region?")["run"]
    assert run["final_sql"] == "" and run["calculation"]["run_id"] == run["id"]
    assert [x["text"] for x in run["calculation"]["definition"]] == ["status is Issued"]
    from types import SimpleNamespace
    from app.routers.chat import shaped
    dto = {"context": {}, "calculation": {"asked": [{"text": "(a OR b)", "sql": True}, {"text": "region is North"}], "definition": [], "other_conditions": 0}}
    out = shaped(dto, SimpleNamespace(role="analyst", show_sql=False))["calculation"]
    assert out["asked"] == [{"text": "region is North"}] and out["other_conditions"] == 1        # counted, never shown as SQL


def test_conditions_in_words():
    from app.explain import conditions
    out = conditions("SELECT a FROM t WHERE t.x IS NULL AND NOT t.y LIKE '%z%' AND t.d BETWEEN '2026-01-01' AND '2026-03-31' "
                     "AND 100 < t.amount GROUP BY a HAVING SUM(t.amount) > 5", "postgres")
    assert [x["text"] for x in out["asked"]] == ["x is blank", "y does not contain z", "d from 2026-01-01 to 2026-03-31",
                                                 "amount is over 100", "total amount is over 5"]
    assert conditions("not sql at all (", "files") == {"asked": [], "definition": [], "other": 0}


def test_reports_tell_blank_from_not_applicable():
    from app.bi_pdf import blank_text
    assert blank_text({"semantic_type": "percentage"}) == "n/a"
    assert blank_text({"semantic_type": "currency", "measure": {"aggregation": "ratio"}}) == "n/a"
    assert blank_text({"semantic_type": "currency"}) == "(blank)" and blank_text({"semantic_type": "category"}) == "(blank)"
