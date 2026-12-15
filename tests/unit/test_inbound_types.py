"""Reply guarantee: every kind of inbound message ends in a reply, a merged reply, staff, or (reactions) feedback."""
from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app import db
from app.inbound import guarantee
from app.infra import office_hours
from app.providers import stt
from app.whatsapp import client as wa
from app.whatsapp.sim_payloads import _envelope, inbound_message, new_wamid
from tests.conftest import seed_report

P = "919900000301"


async def post(client, msg_type="text", text=None, **kw):
    return await client.post("/webhook", json=inbound_message(P, text, msg_type=msg_type, **kw))


async def post_raw(client, msg: dict):
    msg = {"from": P, "id": new_wamid(), "timestamp": "1", **msg}
    return await client.post("/webhook", json=_envelope({"contacts": [{"profile": {"name": "T"}, "wa_id": P}],
                                                         "messages": [msg]}))


def outs():
    return [o["text"] for o in db.col("outbox").find({"phone": P}).sort("_id", 1)]


def ins():
    return list(db.col("messages").find({"phone": P, "direction": "in"}).sort("_id", 1))


async def test_every_type_gets_an_outcome_and_no_ai_call(client, fake_llm):
    seed_report(P)
    for t in ("text", "image", "audio", "sticker", "location", "document", "video", "unsupported"):
        await post(client, t, "hi" if t == "text" else None)
    await post_raw(client, {"type": "contacts", "contacts": [{"name": {"formatted_name": "Dr X"}}]})
    rows = ins()
    assert len(rows) == 9 and all(r.get("outcome") in ("replied", "merged") for r in rows)
    assert not any(r.get("pending_reply") for r in rows)
    texts = outs()
    assert any("voice note" in t for t in texts) and any("location" in t for t in texts)
    assert any("forward the report PDF" in t for t in texts) and any(t.startswith("🙂") for t in texts)
    assert not [c for c in fake_llm.calls if c["purpose"] == "media_vision"]


async def test_reaction_is_silent_feedback_and_thumbs_down_goes_to_review(client, fake_llm):
    seed_report(P)
    await post(client, "text", "hi")
    (row,) = list(db.col("outbox").find({"phone": P}))
    n = len(outs())
    await post_raw(client, {"type": "reaction", "reaction": {"message_id": row["wa_message_id"], "emoji": "👍"}})
    assert len(outs()) == n and db.col("outbox").find_one({"_id": row["_id"]})["feedback"]["score"] == 1
    await post_raw(client, {"type": "reaction", "reaction": {"message_id": row["wa_message_id"], "emoji": "👎"}})
    assert len(outs()) == n  # no reply to a reaction
    assert db.col("outbox").find_one({"_id": row["_id"]})["feedback"]["score"] == -1
    assert db.col("handoffs").find_one({"phone": P, "type": "review"})
    assert ins()[-1]["outcome"] == "ignored"


async def test_reaction_to_unknown_message_is_ignored(client, fake_llm):
    await post_raw(client, {"type": "reaction", "reaction": {"message_id": "wamid.NOPE", "emoji": "👎"}})
    assert outs() == [] and ins()[-1]["outcome"] == "ignored" and not db.col("handoffs").find_one({"type": "review"})


async def test_patient_pdf_is_read_locally_and_compared(client, fake_llm, monkeypatch, sample_pdf):
    seed_report(P, "cbc_report.pdf")

    async def fake_download(self, media_id):
        return sample_pdf.read_bytes(), "application/pdf"
    monkeypatch.setattr(wa.WhatsAppClient, "download_media", fake_download)
    await post(client, "document")
    text = outs()[-1]
    assert "compares with your Test Lab report" in text and "(our report)" in text and "(your file)" in text
    assert "wasn't issued by us" in text and not fake_llm.calls
    assert db.col("audit_log").find_one({"action": "patient_file_read", "phone": P})


async def test_photo_without_vision_asks_to_type(client, fake_llm):
    await post(client, "image")
    assert "can't read photos yet" in outs()[-1] and not fake_llm.calls


async def test_photo_with_vision_uses_claude_and_compares(client, fake_llm, monkeypatch):
    from app.config import settings
    seed_report(P, "cbc_report.pdf")
    monkeypatch.setattr(settings, "media_vision", True)
    monkeypatch.setattr(settings, "anthropic_api_key", "test")

    async def fake_download(self, media_id):
        return b"\xff\xd8jpeg", "image/jpeg"
    monkeypatch.setattr(wa.WhatsAppClient, "download_media", fake_download)
    name = db.col("reports").find_one({"phone": P})["structured"]["tests"][0]["test"]
    fake_llm.responder = lambda m, p: {"is_lab_report": True, "tests": [{"name": name, "value": "9.9", "unit": ""}]}
    await post(client, "image")
    assert f"*{name}*" in outs()[-1] and "9.9" in outs()[-1]
    (call,) = [c for c in fake_llm.calls if c["purpose"] == "media_vision"]
    assert call["messages"][1]["content"][0]["type"] == "image"


async def test_voice_with_configured_stt_is_answered_like_text(client, fake_llm, monkeypatch):
    seed_report(P)

    class FakeSTT:
        name = "fake"

        async def transcribe(self, audio, mime, lang_hint=""):
            return "talk to the lab"

    async def fake_download(self, media_id):
        return b"OggS", "audio/ogg"
    stt.set_stt(FakeSTT())
    monkeypatch.setattr(wa.WhatsAppClient, "download_media", fake_download)
    try:
        await post(client, "audio")
    finally:
        stt.set_stt(None)
    assert "asked the Test Lab team" in outs()[-1] and ins()[-1]["outcome"] == "replied"


async def test_human_request_outside_office_hours_says_when(client, fake_llm, monkeypatch):
    from app.config import settings
    seed_report(P)
    monkeypatch.setattr(settings, "office_hours", "09:00-19:00")
    monkeypatch.setattr(settings, "office_days", "Mon-Sat")
    monkeypatch.setattr(office_hours, "is_open", lambda now=None: False)
    await post(client, "text", "talk to the lab")
    assert "9 AM–7 PM, Mon-Sat" in outs()[-1] and db.col("handoffs").find_one({"phone": P, "type": "human"})


def test_office_hours_calendar(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "office_hours", "09:00-19:00")
    monkeypatch.setattr(settings, "office_days", "Mon-Sat")
    ist = ZoneInfo("Asia/Kolkata")
    assert office_hours.is_open(datetime(2026, 12, 15, 10, 0, tzinfo=ist))      # Tuesday morning
    assert not office_hours.is_open(datetime(2026, 12, 15, 20, 0, tzinfo=ist))  # Tuesday night
    assert not office_hours.is_open(datetime(2026, 12, 13, 10, 0, tzinfo=ist))  # Sunday


async def test_watchdog_alerts_staff_for_a_message_with_no_outcome(fake_llm):
    mid = db.insert("messages", {"phone": P, "direction": "in", "text": "hello", "msg_type": "text",
                                 "pending_reply": True})
    assert await guarantee.check_unanswered() == 0  # too recent
    assert await guarantee.check_unanswered(db.utcnow() + timedelta(minutes=6)) == 1
    assert db.col("handoffs").find_one({"phone": P, "type": "unanswered"})
    assert db.col("messages").find_one({"_id": mid})["outcome"] == "alerted"


async def test_crash_still_replies_and_closes_messages(client, fake_llm, monkeypatch):
    seed_report(P)

    async def boom(*a, **k):
        raise RuntimeError("db down")
    monkeypatch.setattr("app.flow.flush_for", boom)
    await post(client, "text", "hi")
    assert outs() and ins()[-1]["outcome"] == "fallback"


async def test_merged_burst_marks_earlier_messages_merged(client, fake_llm):
    from app.infra.queue import Inbound
    from app.workers.turn_worker import run_turn
    seed_report(P)
    batch = [Inbound(P, {"from": P, "id": new_wamid(), "type": "text", "text": {"body": b}}, "T")
             for b in ("mera hemoglobin", "kitna hai")]
    await run_turn(P, batch)
    assert [r["outcome"] for r in ins()] == ["merged", "replied"]
