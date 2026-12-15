"""Phase 3 delivery: the PDF goes out inside the approved template the moment the report is READY."""
from __future__ import annotations

import json
from datetime import timedelta

import httpx

from app import consent, db, delivery, flow
from app.whatsapp import client as wa
from tests.conftest import seed_report
from tests.unit.test_whatsapp_client import ALLOWED, Recorder

PH = "919900000201"


def seed(phone=PH, name="Mrs. Asha Verma", rid="MSL-102938"):
    seed_report(phone, "lipid_report.pdf", report_id=rid, name=name, with_pdf=True)
    db.col("reports").update_one({"report_id": rid}, {"$set": {"report_date": "2026-12-14"}})
    return rid


def template_rows():
    return list(db.col("outbox").find({"kind": "template"}).sort("_id", 1))


async def test_template_carries_pdf_first_name_and_no_values(fake_llm):
    rid = seed()
    assert await flow.deliver_on_ready(rid) == "template:sent"
    (row,) = template_rows()
    tpl = row["payload"]["template"]
    header, body = tpl["components"][0], tpl["components"][1]
    assert tpl["name"] == "report_ready_v1" and tpl["language"]["code"] == "en"
    assert header["parameters"][0]["document"]["filename"] == "TestLab_Report_Asha_14-Dec-2026.pdf"
    assert [p["text"] for p in body["parameters"]] == ["Asha", "14 Dec 2026", "MSL-102938"]  # first name only
    assert [c["parameters"][0]["payload"] for c in tpl["components"][2:]] == ["summary", "talk_lab"]
    assert "Verma" not in json.dumps(row["payload"]) and "mg/dL" not in json.dumps(row["payload"])
    assert row["pdf_report_id"] == rid and not db.col("outbox").find_one({"status": "pending"})


async def test_sent_once_per_report(fake_llm):
    rid = seed()
    await flow.deliver_on_ready(rid)
    assert await flow.deliver_on_ready(rid) == "template:already_sent"
    assert len(template_rows()) == 1


async def test_live_mode_uploads_pdf_and_puts_media_id_in_header(fake_llm, set_mode):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED)
    rec = Recorder()
    wa.set_client(wa.WhatsAppClient(transport=rec.transport))
    rid = seed(ALLOWED)
    assert (await flow.deliver_on_ready(rid)).startswith("template:sent")
    upload = [r for r in rec.requests if r.url.path.endswith("/media")]
    (send,) = rec.message_sends()
    sent = json.loads(send.content)
    assert len(upload) == 1 and sent["template"]["components"][0]["parameters"][0]["document"]["id"] == "MEDIA123"


async def test_explain_tap_opens_window_and_gets_the_summary_once(client, fake_llm):
    rid = seed()
    await flow.deliver_on_ready(rid)
    r = await client.post("/simulator/send", json={"phone": PH, "text": "Explain my report", "type": "button",
                                                   "reply_id": "summary"})
    out = r.json()["outbox"]
    assert [o["kind"] for o in out] == ["interactive"] and "is ready" in out[0]["text"]
    assert out[0]["text"].count("not a diagnosis") == 1
    r = await client.post("/simulator/send", json={"phone": PH, "text": "Explain my report", "type": "button",
                                                   "reply_id": "summary"})
    assert "is ready" not in r.json()["outbox"][0]["text"]  # the card is not repeated; the overview answers


async def test_no_consent_no_message_and_staff_alerted(fake_llm, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "consent_required", True)
    rid = seed()
    assert await flow.deliver_on_ready(rid) == "consent:missing"
    assert not template_rows() and db.col("handoffs").find_one({"type": "no_consent", "report_id": rid})
    assert db.col("audit_log").find_one({"action": "delivery_skipped_no_consent", "report_id": rid})
    consent.record(PH, "in", "lab_registration")
    db.col("reports").update_one({"report_id": rid}, {"$unset": {"template_sent": ""}})
    assert await flow.deliver_on_ready(rid) == "template:sent"


async def test_opt_in_captured_at_upload(client, fake_llm, sample_pdf):
    r = await client.post("/reports/ingest", headers={"X-API-Key": "lab-key"},
                          data={"phone": PH, "whatsapp_opt_in": "true", "opt_in_source": "billing_counter"},
                          files={"pdf_file": ("r.pdf", sample_pdf.read_bytes(), "application/pdf")})
    assert r.status_code == 200
    p = db.col("patients").find_one({"_id": PH})
    assert p["consent"]["status"] == "in" and p["consent"]["source"] == "billing_counter" and p["consent"]["at"]


async def test_stop_opts_out_and_start_opts_back_in(client, fake_llm, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "consent_required", True)
    consent.record(PH, "in", "lab_registration")
    r = await client.post("/simulator/send", json={"phone": PH, "text": "STOP"})
    assert "won't get any more report messages" in r.json()["outbox"][0]["text"]
    assert consent.status(PH) == "out" and not consent.may_message(PH)
    rid = seed()
    assert await flow.deliver_on_ready(rid) == "consent:missing"
    r = await client.post("/simulator/send", json={"phone": PH, "text": "start"})
    assert "Welcome back" in r.json()["outbox"][0]["text"] and consent.may_message(PH)
    actions = [a["action"] for a in db.col("audit_log").find({"phone": PH}).sort("_id", 1)]
    assert actions[:3] == ["consent_in", "consent_out", "delivery_skipped_no_consent"] and "consent_in" in actions[3:]


async def test_lab_upload_cannot_override_a_whatsapp_stop(client, fake_llm, sample_pdf):
    consent.record(PH, "out", "whatsapp_keyword")
    await client.post("/reports/ingest", headers={"X-API-Key": "lab-key"}, data={"phone": PH, "whatsapp_opt_in": "true"},
                      files={"pdf_file": ("r.pdf", sample_pdf.read_bytes(), "application/pdf")})
    assert consent.status(PH) == "out"


async def test_rejected_template_alerts_staff_and_uses_fallback(fake_llm, set_mode, monkeypatch):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED, REPORT_FALLBACK_TEMPLATE="report_ready_text_v1")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "MEDIA123"})
        if b"report_ready_v1" in request.content:  # paused / not approved
            return httpx.Response(400, json={"error": {"message": "template paused", "code": 132015}})
        return httpx.Response(200, json={"messages": [{"id": "wamid.FALLBACK"}]})
    wa.set_client(wa.WhatsAppClient(transport=httpx.MockTransport(handler)))
    rid = seed(ALLOWED)
    status = await flow.deliver_on_ready(rid)
    assert status == "template:failed,fallback:sent"
    assert db.col("handoffs").find_one({"type": "template_failed", "report_id": rid})
    rep = db.col("reports").find_one({"report_id": rid})
    assert rep["pdf_via_chat"] and rep["delivery"]["fallback_template"]["status"] == "sent"


async def test_legacy_hello_world_still_delivers(fake_llm, set_mode):
    set_mode("mock", REPORT_READY_TEMPLATE="hello_world", REPORT_TEMPLATE_DOCUMENT="false")
    wa.set_client(wa.WhatsAppClient())
    rid = seed()
    assert await flow.deliver_on_ready(rid) == "template:sent,pdf:after_reply"
    (row,) = template_rows()
    assert row["payload"]["template"]["name"] == "hello_world" and "components" not in row["payload"]["template"]


async def test_undelivered_is_retried_once_then_flagged(fake_llm):
    rid = seed()
    await flow.deliver_on_ready(rid)
    later = db.utcnow() + timedelta(hours=7)
    assert await delivery.check_undelivered(later) == {"retried": 1, "flagged": 0}
    assert len([r for r in template_rows() if r["status"] != "superseded"]) == 1
    assert await delivery.check_undelivered(later + timedelta(hours=7)) == {"retried": 0, "flagged": 1}
    assert db.col("handoffs").find_one({"type": "undelivered", "report_id": rid})


async def test_delivered_template_is_not_retried(fake_llm):
    rid = seed()
    await flow.deliver_on_ready(rid)
    (row,) = template_rows()
    wa.apply_status_update(row["wa_message_id"], "delivered")
    assert await delivery.check_undelivered(db.utcnow() + timedelta(hours=7)) == {"retried": 0, "flagged": 0}


def test_first_name_and_filename():
    assert delivery.first_name("Mr. RAHUL kumar sharma") == "Rahul"
    assert delivery.first_name("") == "there"
    assert delivery.report_filename("14-12-2026", "Baby Anaya") == "TestLab_Report_Anaya_14-Dec-2026.pdf"


async def test_upload_without_consent_is_held_and_reupload_with_consent_sends_it(client, fake_llm, monkeypatch,
                                                                                    sample_pdf):
    """Bug: 'Send to WhatsApp' without the consent tick did nothing, and re-uploading the same PDF with the
    tick was treated as a duplicate, so the report was never sent."""
    from app.config import settings
    monkeypatch.setattr(settings, "consent_required", True)
    pdf = sample_pdf.read_bytes()
    r = await client.post("/reports/ingest", headers={"X-API-Key": "lab-key"}, data={"phone": PH},
                          files={"pdf_file": ("r.pdf", pdf, "application/pdf")})
    j = r.json()
    assert j["delivery_status"] == "consent:missing" and j["consent_ok"] is False and not template_rows()
    r = await client.post("/reports/ingest", headers={"X-API-Key": "lab-key"},
                          data={"phone": PH, "whatsapp_opt_in": "true", "opt_in_source": "lab_console"},
                          files={"pdf_file": ("r.pdf", pdf, "application/pdf")})
    j = r.json()
    assert j["duplicate"] and j["delivery_status"].startswith("template:sent") and j["consent_ok"]
    assert len(template_rows()) == 1
    r = await client.post("/reports/ingest", headers={"X-API-Key": "lab-key"},
                          data={"phone": PH, "whatsapp_opt_in": "true"},
                          files={"pdf_file": ("r.pdf", pdf, "application/pdf")})
    assert r.json()["delivery_status"] == "duplicate_upload" and len(template_rows()) == 1  # never twice


async def test_console_knows_consent_is_required(client):
    info = (await client.get("/console/info")).json()
    assert info["consent_required"] is False  # tests run with CONSENT_REQUIRED=false
    page = (await client.get("/")).text
    assert "is not ticked" in page and "NOT sent: no WhatsApp consent" in page
