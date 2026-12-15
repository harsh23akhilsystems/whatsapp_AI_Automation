"""Inbound webhook payload processing (runs in a background task)."""
from __future__ import annotations

import asyncio
import logging

from pymongo.errors import DuplicateKeyError

from app.ai import memory
from app.ai.answer import MEDIA_REPLY, answer_message
from app import db
from app.db import utcnow
from app.utils import is_valid_phone, mask_phone, record_error
from app.whatsapp.client import apply_status_update, get_client

log = logging.getLogger("labbot.conversation")

MEDIA_TYPES = {"image", "audio", "video", "document", "sticker", "location", "contacts", "voice"}

_locks: dict[tuple[int, str], asyncio.Lock] = {}


def _phone_lock(phone: str) -> asyncio.Lock:
    """Serialise processing per phone so memory stays in order (Meta can deliver in bursts)."""
    key = (id(asyncio.get_running_loop()), phone)
    if key not in _locks:
        _locks[key] = asyncio.Lock()
    return _locks[key]


def mark_processed(message_id: str) -> bool:
    """True if this id is new (and now recorded); False if it is a duplicate/retry."""
    try:
        db.col("processed_ids").insert_one({"_id": message_id, "created_at": utcnow()})
        return True
    except DuplicateKeyError:
        return False


def _touch_patient(phone: str, profile_name: str | None) -> None:
    now = utcnow()
    db.col("patients").update_one({"_id": phone}, {"$set": {"last_inbound_at": now},
                                                  "$setOnInsert": {"name": profile_name, "created_at": now}},
                                  upsert=True)


async def process_payload(payload: dict) -> None:
    try:
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for st in value.get("statuses") or []:
                    errs = st.get("errors") or []
                    err = "; ".join(f"{e.get('code')}: {e.get('title')}" for e in errs) or None
                    apply_status_update(st.get("id", ""), st.get("status", ""), err)
                    if st.get("status") == "failed":
                        record_error("meta_status", f"message to {mask_phone(st.get('recipient_id'))} failed: {err}")
                contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
                for msg in value.get("messages") or []:
                    await handle_message(msg, contacts.get(msg.get("from")))
    except Exception as e:  # noqa: BLE001 - background task: never crash silently
        log.exception("webhook processing failed")
        record_error("webhook", f"{type(e).__name__}: {str(e)[:300]}")


async def handle_message(msg: dict, profile_name: str | None = None) -> None:
    phone, wa_id, mtype = str(msg.get("from", "")), msg.get("id"), msg.get("type", "")
    if not wa_id or not is_valid_phone(phone):
        return
    if not mark_processed(wa_id):
        log.info("duplicate message %s ignored", wa_id[-8:])
        return

    client = get_client()
    async with _phone_lock(phone):
        _touch_patient(phone, profile_name)  # opens the 24h window
        await client.mark_read(wa_id)
        await client.flush_pending(phone)    # reports waiting for the window

        if mtype == "text":
            body = ((msg.get("text") or {}).get("body") or "").strip()
        elif mtype == "button":  # quick-reply button on a template
            body = ((msg.get("button") or {}).get("text") or "").strip()
        elif mtype == "interactive":
            it = msg.get("interactive") or {}
            body = ((it.get("button_reply") or it.get("list_reply") or {}).get("title") or "").strip()
        else:
            body = ""

        if not body:
            memory.save_message(phone, "in", f"[{mtype}]", msg_type=mtype or "unknown", wa_message_id=wa_id)
            await client.send_text(phone, MEDIA_REPLY)
            memory.save_message(phone, "out", MEDIA_REPLY, meta={"kind": "media_reply"})
            return

        in_id = memory.save_message(phone, "in", body, wa_message_id=wa_id)
        ans = await answer_message(phone, body, inbound_id=in_id)
        if ans.handoff:
            db.insert("handoffs", {"phone": phone, "reason": body[:500], "resolved": False})
        res = await client.send_text(phone, ans.reply)
        memory.save_message(phone, "out", ans.reply, meta={
            "handoff": ans.handoff, "language": ans.language, "used_tests": ans.used_tests,
            "events": ans.events, "disclaimer": "disclaimer" in ans.events, "outbox_id": res.outbox_id,
        })
        log.info("replied to %s (events=%s)", mask_phone(phone), ",".join(ans.events) or "-")
