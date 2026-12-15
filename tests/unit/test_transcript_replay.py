"""Replay of the live-test chat (phase 2, section 1) through webhook -> queue -> worker -> handlers.

Before: after "Talk to the lab" the bot went silent; counts didn't add up; "most results look fine".
After: every message gets a reply, the bot keeps answering, the merged cholesterol answer is built by code.
"""
from __future__ import annotations

import asyncio

from app import db
from app.whatsapp.sim_payloads import inbound_message
from tests.conftest import seed_report
from tests.unit.test_handlers import LIPID

PH = "919900000055"


async def _post(client, text=None, reply_id=""):
    payload = inbound_message(PH, text, "interactive" if reply_id else "text", reply_id=reply_id)
    r = await client.post("/webhook", json=payload)
    assert r.status_code == 200


def _outbox_after(n: int) -> list[dict]:
    return list(db.col("outbox").find({"phone": PH}).sort("_id", 1))[n:]


async def test_live_chat_replay_every_message_answered(client, fake_llm, monkeypatch):
    seed_report(PH, "lipid_report.pdf", report_id="R-T")
    db.col("reports").update_one({"report_id": "R-T"}, {"$set": {"structured.tests": LIPID}})
    db.col("patients").update_one({"_id": PH}, {"$set": {"last_inbound_at": db.utcnow()}}, upsert=True)
    transcript: list[tuple[str, list[str]]] = []

    async def say(text=None, reply_id=""):
        before = db.col("outbox").count_documents({"phone": PH})
        await _post(client, text, reply_id)
        out = [o.get("text") or "" for o in _outbox_after(before)]
        transcript.append((text or f"[tap {reply_id}]", out))
        assert out, f"no reply to {text or reply_id!r}"  # never silent
        return out

    await say("hi")
    await say(reply_id="summary")
    # two quick messages: debounced into one turn (here: QUEUE_INLINE, sent together as one burst text)
    chol = await say("mera cholestrol high h ya low\nnon- hdl cholesterol kitna h")
    assert chol[0].startswith("Haan, aapka cholesterol *high* hai 🔴")
    assert "Non-HDL Cholesterol:* 235 mg/dL (normal 130 se kam)" in chol[0]
    await say(reply_id="talk_lab")
    after = await say("aur ye kitna hona chahiye?")  # the bug: this used to get no reply at all
    assert "normal 200 mg/dL se kam (aapka 302 🔴)" in after[0]
    await say("vitamin d kam hai kya")
    await say("thanks")
    assert not fake_llm.calls  # all of this was built by code, no AI call
    for msg, out in transcript:  # printed with -s: the "after" half of the before/after replay
        print(f"\n> {msg}\n" + "\n---\n".join(out))
    await asyncio.sleep(0)
