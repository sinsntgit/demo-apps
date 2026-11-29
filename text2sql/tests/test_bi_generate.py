"""AI based Business Intelligence Assistant (step 2): plan -> specification -> validation, with the stand-in model.

The rules: in the default mode the AI sees names and counts, never values; with the opt-in it sees small computed figures,
never rows; an AI statement with a figure that does not match the data is removed; unsafe or invalid components are removed
(one repair round); key figures and attention flags are computed by the server; only your own answers can be used."""
import json

import pytest

from tests.conftest import H
from tests.test_platform import ask


@pytest.fixture(scope="module")
def two(admin):
    client, conn, model = admin
    a = ask(client, conn, model, "revenue by region")["run"]
    b = ask(client, conn, model, "revenue by month")["run"]
    return client, model, a, b


def _gen(client, model, a, b, **kw):
    r = client.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{a['id']}", f"r{b['id']}"], "model_id": model, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _all(spec):
    return {c["component_id"]: c for s in spec["sections"] for c in s["components"]}


def _values_in(rows):
    return {f"{v:.2f}" for r in rows for v in r if isinstance(v, float)} | {str(v) for r in rows for v in r if isinstance(v, int) and v > 99}


def test_names_only_the_ai_sees_no_values(two, fake_llm):
    client, model, a, b = two
    before = len(fake_llm.REQUESTS)
    out = _gen(client, model, a, b, title="Retail review", audience="CFO", template="sales")
    assert out["valid"], out["errors"]
    sent = json.dumps(fake_llm.REQUESTS[before:])
    assert out["generation"]["calls"] == 2 and out["generation"]["mode"] == "names only" and out["generation"]["prompt_version"] == "bi-1"
    assert "revenue by region" in sent and '\\"semantic_type\\"' in sent and "Sales performance" in sent
    assert '\\"totals\\":' not in sent                                   # no figures field in names-only mode
    for v in _values_in(a["rows"] + b["rows"]):
        assert v not in sent, v                                          # not one value from either answer
    for region in {r[0] for r in a["rows"]}:
        assert f'\\"{region}\\"' not in sent
    comps = _all(out["spec"])
    assert out["spec"]["title"] == "Retail review" and out["spec"]["audience"] == "CFO"
    assert {"kpi_1", "bars_1", "share_1", "trend_2", "computed_key_figures"} <= set(comps)
    facts = comps["computed_key_figures"]["items"]
    assert facts and all(f["source"] == "computed" and f["kind"] == "fact" for f in facts)
    assert comps["note_1"]["items"][0]["source"] == "ai" and comps["note_1"]["items"][0]["kind"] == "interpretation"
    assert out["values"]["kpi_1"]["value"] == pytest.approx(sum(r[1] for r in a["rows"]))      # computed on the server
    assert any("ignored unsupported properties: recommendations_note" in w for w in out["warnings"])
    assert out["generation"]["ai_saw"][0]["question"] == "revenue by region"                  # shown to people who see SQL
    audit = client.get("/api/admin/audit", params={"action": "bi.report_generated"}).json()["items"]
    assert audit and "names only" in audit[0]["detail"] and "prompt bi-1" in audit[0]["detail"]


def test_made_up_figures_unsafe_text_and_bad_references_are_removed(two):
    client, model, a, b = two
    out = _gen(client, model, a, b, title="Fabricate and inject test")
    comps = _all(out["spec"])
    assert not any(k.startswith("made_up") for k in comps) and any("does not match the data (47%)" in w for w in out["warnings"])
    assert not any(k.startswith("evil") for k in comps) and any("unsafe text" in e for e in out["errors"])
    assert "alert(1)" not in json.dumps(out["spec"]) and "evil.example" not in json.dumps(out["spec"])
    out = _gen(client, model, a, b, title="Invalid columns test")
    assert out["generation"]["calls"] == 3 and out["valid"], out["errors"]     # one repair round fixed it
    assert not any(k.startswith("ghost") for k in _all(out["spec"]))


def test_flags_are_computed_by_the_server(two):
    client, model, a, b = two
    out = _gen(client, model, a, b)
    flags = _all(out["spec"]).get("computed_attention", {}).get("items", [])
    v = out["values"]["kpi_2"]
    if v.get("caution"):
        assert any("is complete before comparing" in f["text"] for f in flags)
    elif v.get("previous", {}).get("change_pct", 0) <= -10:
        assert any("Look into the fall" in f["text"] for f in flags)
    assert all(f["source"] == "computed" and f["kind"] == "recommendation" for f in flags)


def test_with_totals_switched_on_the_ai_sees_figures_but_never_rows(two, fake_llm):
    client, model, a, b = two
    client.put("/api/admin/settings", headers=H, json={"bi_ai_sees_totals": True})
    try:
        assert client.get("/api/bi/options").json()["ai_sees_totals"] is True
        before = len(fake_llm.REQUESTS)
        out = _gen(client, model, a, b, title="Fabricate with totals")
        sent = json.dumps(fake_llm.REQUESTS[before:])
        total = round(sum(r[1] for r in a["rows"]), 2)
        assert out["generation"]["mode"] == "with totals" and str(total) in sent
        months = sorted(b["rows"], key=lambda r: r[0])
        middle = months[len(months) // 2][1]
        assert f"{middle:.2f}" not in sent and str(round(middle, 2)) not in sent     # a mid-period month: not a total, not sent
        comps = _all(out["spec"])
        assert comps["total_note_1"]["items"][0]["text"].startswith("The total revenue is")       # a real total: kept
        assert not any(k.startswith("made_up") for k in comps)                                  # a made-up one: removed
    finally:
        client.put("/api/admin/settings", headers=H, json={"bi_ai_sees_totals": False})
    audit = client.get("/api/admin/audit", params={"action": "settings.updated"}).json()["items"]
    assert any("bi_ai_sees_totals=True" in i["detail"] for i in audit)


def test_only_your_own_answers_and_known_templates(two):
    from tests.test_reports import _login
    client, model, a, b = two
    other, _ = _login(client, "bi-gen-other@test.local")
    r = other.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{a['id']}", f"r{b['id']}"]})
    assert r.status_code == 400 and "None of the selected answers" in r.json()["detail"]
    r = client.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{a['id']}"], "template": "astrology"})
    assert r.status_code == 400
