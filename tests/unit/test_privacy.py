"""Identity and privacy (phase 3, section 3.2). Fake AI, mock WhatsApp."""
from __future__ import annotations

import time

import httpx
import pytest
from cryptography.fernet import Fernet

from app import db, flow
from app.ai.answer import answer_message
from app.config import settings
from app.privacy import crypto, links
from app.privacy.erase import erase
from tests.conftest import seed_report
from tests.unit.test_understanding import row

PH = "919900000501"
OTHER = "919900000502"


def two_people():
    seed_report(PH, "lipid_report.pdf", report_id="R-MOM", name="Sunita Verma")
    seed_report(PH, "lipid_report.pdf", report_id="R-KID", name="Aarav Verma", report_date="2026-12-10")
    db.col("reports").update_one({"report_id": "R-MOM"}, {"$set": {"structured.tests": [
        row("Hemoglobin", "10.9", "g/dL", "12 - 16")]}})
    db.col("reports").update_one({"report_id": "R-KID"}, {"$set": {"structured.tests": [
        row("Hemoglobin", "13.1", "g/dL", "11 - 14")]}})


async def say(client, text, phone=PH, **kw):
    r = await client.post("/simulator/send", json={"phone": phone, "text": text, **kw})
    assert r.status_code == 200, r.text
    return r.json()["outbox"]


# ------------------------------------------------------------ family numbers ---

async def test_family_number_asks_whose_report_then_answers_the_question(client, fake_llm):
    two_people()
    out = await say(client, "is my hemoglobin normal")
    assert out[0]["kind"] == "interactive" and "more than one person" in out[0]["text"]
    rows = out[0]["ui"]["list"]["rows"]
    assert {r["id"] for r in rows} == {"person:R-MOM", "person:R-KID"} and "10.9" not in out[0]["text"]
    out = await say(client, "Sunita · 9 Dec", type="interactive", reply_id="person:R-MOM", reply_kind="list")
    text = " ".join(o["text"] for o in out)
    assert "10.9" in text and "13.1" not in text  # the stored question is answered for the chosen person only


async def test_family_choice_is_remembered_and_switch_shows_list_again(client, fake_llm):
    two_people()
    await say(client, "hi")
    await say(client, "Aarav", type="interactive", reply_id="person:R-KID", reply_kind="list")
    out = await say(client, "is my hemoglobin normal")
    assert "13.1" in out[0]["text"] and "10.9" not in out[0]["text"]
    out = await say(client, "switch")
    assert "more than one person" in out[0]["text"]


async def test_cannot_pick_another_numbers_report(client, fake_llm):
    two_people()
    seed_report(OTHER, "lipid_report.pdf", report_id="R-STRANGER", name="Someone Else")
    await say(client, "x", type="interactive", reply_id="person:R-STRANGER", reply_kind="list")
    assert db.col("patients").find_one({"_id": PH}).get("active_report_id") != "R-STRANGER"


async def test_new_report_becomes_active_for_family_number(fake_llm):
    two_people()
    await flow.deliver_on_ready("R-KID")
    assert db.col("patients").find_one({"_id": PH})["active_report_id"] == "R-KID"
    ans = await answer_message(PH, "is my hemoglobin normal")
    assert "13.1" in ans.reply


async def test_single_person_number_is_never_asked(fake_llm):
    seed_report(PH, "lipid_report.pdf", report_id="R-1", name="Sunita Verma")
    seed_report(PH, "lipid_report.pdf", report_id="R-2", name="Sunita  verma", report_date="2026-12-10")
    ans = await answer_message(PH, "hi")
    assert "family_pick" not in ans.events


# ------------------------------------------------------------- verification ---

async def test_last4_verification_before_report_details(client, fake_llm, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "verify_mode", "last4")
    seed_report(PH, "lipid_report.pdf", report_id="MSL-102938", name="Sunita Verma")
    out = await say(client, "what is my cholesterol")
    assert "last 4 characters" in out[0]["text"] and "mg/dL" not in out[0]["text"]
    out = await say(client, "1111")
    assert "doesn't match" in out[0]["text"]
    out = await say(client, "2938")
    assert "Cholesterol" in " ".join(o["text"] for o in out)  # the original question, answered
    out = await say(client, "what is my hdl")
    assert "last 4" not in out[0]["text"]
    assert db.col("audit_log").find_one({"phone": PH, "action": "identity_verified"})


async def test_three_wrong_answers_lock_and_alert(client, fake_llm, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "verify_mode", "last4")
    seed_report(PH, "lipid_report.pdf", report_id="MSL-102938")
    await say(client, "what is my cholesterol")
    for _ in range(3):
        out = await say(client, "0000")
    assert "paused report details" in out[0]["text"]
    assert db.col("handoffs").find_one({"phone": PH, "type": "human"})
    out = await say(client, "2938")
    assert "paused for a short while" in out[0]["text"]


async def test_emergency_never_waits_for_verification(client, fake_llm, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "verify_mode", "last4")
    seed_report(PH, "lipid_report.pdf", report_id="MSL-102938")
    out = await say(client, "I have chest pain and can't breathe")
    assert "112" in out[0]["text"]


async def test_dob_verification_when_lab_sends_dob(client, fake_llm, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "verify_mode", "dob")
    seed_report(PH, "lipid_report.pdf", report_id="R-D")
    db.col("reports").update_one({"report_id": "R-D"}, {"$set": {"patient_dob": "1980-03-07"}})
    out = await say(client, "what is my cholesterol")
    assert "date of birth" in out[0]["text"]
    out = await say(client, "07/03/1980")
    assert "Cholesterol" in " ".join(o["text"] for o in out)


# ------------------------------------------------------------- DPDP erasure ---

@pytest.mark.parametrize("text,tap", [("please delete my data", ""), ("mera data delete karo", ""), ("मेरी जानकारी हटाएं", ""),
                                      ("Yes, delete", "erase:yes")])  # a button from an older chat
async def test_patients_can_only_read(client, fake_llm, text, tap):
    seed_report(PH, "lipid_report.pdf", report_id="R-E", with_pdf=True)
    before = db.col("reports").find_one({"report_id": "R-E"})
    out = await say(client, text, **({"type": "interactive", "reply_id": tap} if tap else {}))
    assert settings.lab_name in out[0]["text"] and [b["id"] for b in out[0]["ui"]["buttons"]] == ["talk_lab"]
    after = db.col("reports").find_one({"report_id": "R-E"})
    assert (after["pdf"], after["structured"], after.get("erased_at")) == (before["pdf"], before["structured"], None)
    assert db.col("messages").count_documents({"phone": PH}) > 0
    assert (db.col("patients").find_one({"_id": PH}).get("consent") or {}).get("status") != "out"


def test_lab_deletion_touches_only_this_number():
    seed_report(PH, "lipid_report.pdf", report_id="R-E", with_pdf=True)
    seed_report(OTHER, "lipid_report.pdf", report_id="R-KEEP", with_pdf=True)
    erase(PH)
    rep = db.col("reports").find_one({"report_id": "R-E"})
    assert rep["erased_at"] and "pdf" not in rep and "structured" not in rep
    assert db.col("reports").find_one({"report_id": "R-KEEP"})["pdf"]
    entry = db.col("audit_log").find_one({"action": "data_erased"})
    assert entry["phone"] is None and entry["details"]["phone_hash"] and entry["actor"] == "staff"


def test_erased_report_is_never_used():
    seed_report(PH, "lipid_report.pdf", report_id="R-E")
    erase(PH)
    from app.ai.answer import load_reports
    assert load_reports(PH) == []


async def test_access_log_lists_staff_views(client, fake_llm):
    seed_report(PH, "lipid_report.pdf", report_id="R-A")
    await client.get(f"/admin/conversations/{PH}", headers={"X-API-Key": "admin-key"})
    out = await say(client, "who has seen my data")
    assert "staff viewed chat" in out[0]["text"]


# ------------------------------------------------------- encryption at rest ---

async def test_pdf_encrypted_at_rest_when_key_set(client, fake_llm, monkeypatch, sample_pdf):
    from app.config import settings
    monkeypatch.setattr(settings, "data_encryption_key", Fernet.generate_key().decode())
    r = await client.post("/reports/ingest", headers={"X-API-Key": "lab-key"}, data={"phone": PH},
                          files={"pdf_file": ("r.pdf", sample_pdf.read_bytes(), "application/pdf")})
    rid = r.json()["report_id"]
    raw = bytes(db.col("reports").find_one({"report_id": rid})["pdf"])
    assert raw.startswith(crypto.PREFIX) and b"%PDF" not in raw
    assert db.load_pdf(rid).startswith(b"%PDF")


def test_plain_pdfs_still_read_without_key():
    assert crypto.unseal(b"%PDF-1.4 x") == b"%PDF-1.4 x"


# ----------------------------------------------------------- signed links ---

def _link_settings(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "public_base_url", "https://lab.example")
    monkeypatch.setattr(settings, "link_secret", "s3cret")


async def test_signed_link_opens_pdf_and_is_audited(client, monkeypatch):
    _link_settings(monkeypatch)
    seed_report(PH, "lipid_report.pdf", report_id="R-L", with_pdf=True)
    url = links.make("R-L")
    assert url.startswith("https://lab.example/r/")
    r = await client.get(url.replace("https://lab.example", ""))
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and r.headers["cache-control"] == "no-store"
    assert db.col("audit_log").find_one({"action": "pdf_link_opened", "report_id": "R-L"})


async def test_tampered_or_expired_link_refused(client, monkeypatch):
    _link_settings(monkeypatch)
    seed_report(PH, "lipid_report.pdf", report_id="R-L", with_pdf=True)
    token = links.make("R-L").rsplit("/", 1)[1]
    body, sig = token.split(".")
    forged = links.make("R-OTHER").rsplit("/", 1)[1].split(".")[0] + "." + sig
    assert (await client.get(f"/r/{forged}")).status_code == 404
    old = links.make("R-L", hours=1, now=time.time() - 7200).rsplit("/", 1)[1]
    assert (await client.get(f"/r/{old}")).status_code == 404


def test_no_link_without_configuration():
    assert links.make("R-L") is None


async def test_too_large_pdf_goes_as_link_after_fallback(fake_llm, monkeypatch):
    from app.config import settings
    _link_settings(monkeypatch)
    monkeypatch.setattr(settings, "pdf_link_above_mb", 0.000001)
    monkeypatch.setattr(settings, "report_fallback_template", "report_ready_text_v1")
    seed_report(PH, "lipid_report.pdf", report_id="R-BIG", with_pdf=True)
    db.col("reports").update_one({"report_id": "R-BIG"}, {"$set": {"pdf_size": 50_000_000}})
    assert await flow.deliver_on_ready("R-BIG") == "template:failed,fallback:sent"
    assert db.col("handoffs").find_one({"type": "template_failed", "report_id": "R-BIG"})
    db.col("patients").update_one({"_id": PH}, {"$set": {"last_inbound_at": db.utcnow()}})
    await flow.flush_for(PH)
    texts = [o["text"] for o in db.col("outbox").find({"phone": PH})]
    assert any("https://lab.example/r/" in t for t in texts)
    assert not db.col("outbox").find_one({"phone": PH, "kind": "document"})


async def test_failed_status_alerts_staff_and_sends_sms_link(client, fake_llm, monkeypatch):
    from app.providers import notify
    _link_settings(monkeypatch)
    sent = []

    class FakeSMS:
        name = "fake"

        async def send(self, to, text):
            sent.append((to, text))
            return True
    notify.set_providers(sms=FakeSMS())
    try:
        seed_report(PH, "lipid_report.pdf", report_id="R-F", with_pdf=True)
        await flow.deliver_on_ready("R-F")
        row = db.col("outbox").find_one({"kind": "template"})
        from app.whatsapp.sim_payloads import status_update
        await client.post("/webhook", json=status_update(row["wa_message_id"], "failed", PH,
                                                         {"code": 131026, "title": "Message undeliverable"}))
    finally:
        notify.set_providers()
    assert db.col("handoffs").find_one({"type": "send_failed", "report_id": "R-F"})
    assert sent and "https://lab.example/r/" in sent[0][1]


# --------------------------------------------------------------- rate limit ---

async def test_rate_limit_sends_one_notice(client, fake_llm, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "rate_limit_per_min", 3)
    seed_report(PH, "lipid_report.pdf", report_id="R-R")
    for i in range(6):
        await say(client, f"hi {i}")
    texts = [o["text"] for o in db.col("outbox").find({"phone": PH})]
    assert sum("sending messages very fast" in t for t in texts) == 1
    assert not db.col("messages").find_one({"phone": PH, "direction": "in", "pending_reply": True})


async def test_webhook_rejects_bad_signature(monkeypatch):
    from app.config import settings
    from app.main import app
    monkeypatch.setattr(settings, "whatsapp_app_secret", "real-secret")
    monkeypatch.setattr(settings, "whatsapp_mode", "dry_run")  # mock mode skips the check for local testing
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post("/webhook", content=b"{}", headers={"X-Hub-Signature-256": "sha256=bad",
                                                             "Content-Type": "application/json"})
    assert r.status_code in (401, 403)
