"""AI based Business Intelligence Assistant: scheduled emails and PowerPoint.

The rules: an AI report is scheduled through the same Schedule window as designer reports; each run saves the owner's PDF
as a saved copy and keeps the run in the refresh history; every recipient with an account gets a PDF made with *their*
access (their data filters apply), outside addresses get the owner's copy; a recipient who can see nothing of the report
is skipped and the run says so. The PowerPoint deck holds the viewer's own figures, says when data is illustrative, and
is refused to other companies; exports are audited."""
import base64
import datetime as dt
import email
import io
from email import policy

import pytest

from tests.conftest import H
from tests.test_platform import ask
from tests.test_reports import _login

SMTP_PORT = 8799


def _pdf_text(content: bytes) -> str:
    import pypdfium2
    doc = pypdfium2.PdfDocument(content)
    return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))


def _deck_text(content: bytes) -> str:
    from pptx import Presentation
    prs = Presentation(io.BytesIO(content))
    out = []
    for s in prs.slides:
        for sh in s.shapes:
            if sh.has_text_frame:
                out.append(sh.text_frame.text)
            if sh.has_table:
                out += [c.text for row in sh.table.rows for c in row.cells]
    return "\n".join(out)


@pytest.fixture(scope="module")
def sched(admin):
    client, conn, model = admin
    a = ask(client, conn, model, "revenue by region")["run"]
    b = ask(client, conn, model, "revenue by month")["run"]
    gen = client.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{a['id']}", f"r{b['id']}"], "title": "Weekly AI review"}).json()
    rid = client.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    v, vid = _login(client, "bi-sched-north@test.local", name="Nora North")
    f = client.post("/api/admin/filters", headers=H, json={"connection_id": conn, "table_name": "customers", "condition": "region = 'North'",
                                                           "scope": "user", "user_id": vid}).json()["id"]
    state = {"c": client, "conn": conn, "a": a, "id": rid, "v": v, "vid": vid}
    yield state
    client.delete(f"/api/admin/filters/{f}", headers=H)
    client.delete(f"/api/reports/{rid}", headers=H)                              # no schedule left behind for other tests
    if state.get("sender"):
        client.delete(f"/api/admin/senders/{state['sender']}", headers=H)


def _run_with_sink(fn):
    from aiosmtpd.controller import Controller
    inbox = []

    class Sink:
        async def handle_DATA(self, server, session, envelope):
            inbox.append(envelope)
            return "250 OK"
    server = Controller(Sink(), hostname="127.0.0.1", port=SMTP_PORT)
    server.start()
    try:
        fn()
    finally:
        server.stop()
    return inbox


def _attachment(envelope) -> bytes:
    m = email.message_from_bytes(envelope.content, policy=policy.default)
    part = next(p for p in m.walk() if p.get_content_type() == "application/pdf")
    return part.get_payload(decode=True) or base64.b64decode(part.get_payload())


def test_a_scheduled_ai_report_emails_each_person_their_own_figures(sched):
    from app import reporting
    from app.db import SessionLocal
    from app.models import Report
    c, rid, a = sched["c"], sched["id"], sched["a"]
    sender = c.post("/api/admin/senders", headers=H, json={"label": "BI mailbox", "from_email": "bi@test.local", "mode": "smtp",
                                                           "host": "127.0.0.1", "port": SMTP_PORT}).json()
    sched["sender"] = sender["id"]
    s = c.put(f"/api/reports/{rid}/schedule", headers=H, json={
        "enabled": True, "frequency": "weekly", "weekday": 0, "time": "08:00", "tz": "UTC", "sender_id": sender["id"],
        "user_ids": [sched["vid"]], "recipients": ["cfo@outside.test"], "email_subject": "{{report_title}} for {{recipient_name}}"})
    assert s.status_code == 200, s.text
    assert s.json()["recipient_count"] == 2 and s.json()["next_run_at"]
    pv = c.post(f"/api/reports/{rid}/email-preview", headers=H, json={"email_subject": "{{report_title}}", "frequency": "weekly", "tz": "UTC"}).json()
    assert pv["subject"] == "Weekly AI review"
    assert c.get(f"/api/reports/{rid}").json()["scheduled"]

    def fire():
        with SessionLocal() as db:
            db.get(Report, rid).next_run_at = dt.datetime.utcnow() - dt.timedelta(minutes=1)
            db.commit()
        assert reporting.run_due() >= 1
        assert reporting.run_due() == 0                         # claimed once
    inbox = _run_with_sink(fire)
    mine = [e for e in inbox if e.rcpt_tos in (["bi-sched-north@test.local"], ["cfo@outside.test"])]
    assert [e.rcpt_tos for e in mine] == [["bi-sched-north@test.local"], ["cfo@outside.test"]]
    north = next(r[1] for r in a["rows"] if r[0] == "North")
    theirs, outside = _pdf_text(_attachment(mine[0])), _pdf_text(_attachment(mine[1]))
    assert "Weekly AI review" in theirs and f"{north:,.2f}" in theirs and "South" not in theirs and "Nora North" in theirs   # their filter
    assert "South" in outside and "Illustrative" in outside                                                              # the owner's copy
    m = email.message_from_bytes(mine[0].content, policy=policy.default)
    assert m["subject"] == "Weekly AI review for Nora North"
    copies = c.get(f"/api/reports/{rid}/snapshots").json()
    assert copies[0]["trigger"] == "schedule" and copies[0]["status"] == "ok" and len(copies[0]["emailed_to"]) == 2
    saved = c.get(f"/api/reports/{rid}/snapshots/{copies[0]['id']}/pdf")
    assert saved.status_code == 200 and "Weekly AI review" in _pdf_text(saved.content)
    hist = c.get(f"/api/bi/reports/{rid}/refreshes").json()
    assert hist[0]["details"].get("trigger") == "schedule" and hist[0]["status"] == "ok"


def test_a_recipient_who_can_see_nothing_is_skipped_and_said(sched):
    c, rid, conn = sched["c"], sched["id"], sched["conn"]
    cc = next(x for x in c.get("/api/connections").json() if x["id"] == conn)
    c.put(f"/api/connections/{conn}/access", headers=H, json={"user_ids": []})
    c.put(f"/api/connections/{conn}", headers=H, json={**cc, "restricted": True})
    try:
        out = {}
        _run_with_sink(lambda: out.update(c.post(f"/api/reports/{rid}/snapshots", headers=H, json={"send": True}).json()))
        assert out["status"] == "ok"                                                   # the owner's copy is still made
        assert "Nora North cannot see anything" in out["note"] and out["emailed_to"] == ["cfo@outside.test"]
    finally:
        c.put(f"/api/connections/{conn}", headers=H, json={**cc, "restricted": False})


def test_powerpoint_has_the_viewers_figures_and_is_audited(sched):
    c, rid, a = sched["c"], sched["id"], sched["a"]
    r = c.get(f"/api/bi/reports/{rid}/pptx")
    assert r.status_code == 200 and r.content[:2] == b"PK" and "Weekly-AI-review.pptx" in r.headers["content-disposition"]
    text = _deck_text(r.content)
    south = next(r_[1] for r_ in a["rows"] if r_[0] == "South")
    for want in ("Weekly AI review", "Notes and caveats", "Illustrative figures", f"{south:,.2f}", "from the data"):
        assert want in text, want
    v = sched["v"]
    c.put(f"/api/reports/{rid}/shares", headers=H, json={"shares": [{"scope": "user", "user_id": sched["vid"], "can_edit": False}]})
    theirs = _deck_text(v.get(f"/api/bi/reports/{rid}/pptx").content)
    north = next(r_[1] for r_ in a["rows"] if r_[0] == "North")
    assert f"{north:,.2f}" in theirs and f"{south:,.2f}" not in theirs
    assert any(f"report #{rid}" in i["detail"] and "pptx" in i["detail"] for i in c.get("/api/admin/audit", params={"action": "bi.report_exported"}).json()["items"])
    assert c.get(f"/api/reports/{rid}/pptx").status_code == 400                         # the designer's deck refuses, pointing to Export
    from tests.test_tenancy import _sign_in
    made = c.post("/api/admin/companies", headers=H, json={"name": "Epsilon Deck Ltd", "admin_email": "boss@epsilon.test", "admin_name": "Ed Eps", "samples": False}).json()
    g = _sign_in("boss@epsilon.test", made["temporary_password"])
    assert g.get(f"/api/bi/reports/{rid}/pptx").status_code == 404
    assert g.put(f"/api/reports/{rid}/schedule", headers=H, json={"enabled": True}).status_code == 404
    assert v.put(f"/api/reports/{rid}/schedule", headers=H, json={"enabled": True}).status_code in (403, 404)       # viewers cannot schedule


def test_fmcg_pilot_deck_uses_rupees_the_indian_way(admin):
    from tests.test_bi_pilot import SPEC
    client, _, model = admin
    conn = next(x for x in client.get("/api/connections").json() if x["name"] == "Sample: FMCG distribution")
    runs = [ask(client, conn["id"], model, q)["run"] for q in SPEC["pilot_questions"][:2]]
    gen = client.post("/api/bi/generate", headers=H, json={"result_ids": [f"r{r['id']}" for r in runs], "template": "sales_profit_receivables"}).json()
    rid = client.post("/api/bi/reports", headers=H, json={"spec": gen["spec"], "result_ids": list(gen["results"])}).json()["id"]
    text = _deck_text(client.get(f"/api/bi/reports/{rid}/pptx").content)
    from app.bi_pdf import inr
    assert " Cr" in text and inr(runs[0]["rows"][0][1], compact=False) in text and "Sales, Profitability and Receivables Review" in text
    client.delete(f"/api/reports/{rid}", headers=H)
