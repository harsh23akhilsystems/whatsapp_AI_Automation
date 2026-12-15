"""Inbound webhook payload processing (runs in a background task)."""
from __future__ import annotations

import asyncio
import logging

from pymongo.errors import DuplicateKeyError

from app.ai import memory
from app.ai import guardrails as G
from app.ai.answer import MEDIA_REPLY, answer_message, bot_paused
from app.config import settings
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


def _parse_inbound(msg: dict) -> tuple[str, str, str]:
    """(text, interactive_id, type). Button/list taps give their title as text and their id."""
    mtype = msg.get("type", "")
    if mtype == "text":
        return ((msg.get("text") or {}).get("body") or "").strip(), "", mtype
    if mtype == "button":  # quick-reply button on a template
        b = msg.get("button") or {}
        return (b.get("text") or "").strip(), (b.get("payload") or "").strip()[:200], mtype
    if mtype == "interactive":
        it = msg.get("interactive") or {}
        r = it.get("button_reply") or it.get("list_reply") or {}
        return (r.get("title") or "").strip(), (r.get("id") or "").strip()[:200], mtype
    return "", "", mtype


async def handle_message(msg: dict, profile_name: str | None = None) -> None:
    phone, wa_id = str(msg.get("from", "")), msg.get("id")
    if not wa_id or not is_valid_phone(phone):
        return
    if not mark_processed(wa_id):  # Meta retries / duplicate deliveries
        log.info("duplicate message %s ignored", wa_id[-8:])
        return

    from app import flow
    client = get_client()
    async with _phone_lock(phone):
        _touch_patient(phone, profile_name)  # opens the 24h window
        await client.mark_read(wa_id, typing=True)
        flushed = await flow.flush_for(phone)  # a report waiting for the window: PDF + summary now

        body, iid, mtype = _parse_inbound(msg)
        if not body and not iid:
            memory.save_message(phone, "in", f"[{mtype}]", msg_type=mtype or "unknown", wa_message_id=wa_id)
            await client.send_text(phone, MEDIA_REPLY)
            memory.save_message(phone, "out", MEDIA_REPLY, meta={"kind": "media_reply"})
            return

        in_id = memory.save_message(phone, "in", body or iid, msg_type="text", wa_message_id=wa_id,
                                    meta={"interactive_id": iid} if iid else None)
        if bot_paused(phone) and not G.is_emergency(body):
            log.info("bot paused for %s (lab team handling); message stored only", mask_phone(phone))
            return
        if flushed:
            from app.ai.router import route
            if route(body, iid).intent in ("greeting", "thanks", "get_report"):  # the summary just sent is the answer
                return
        await respond(phone, body, interactive_id=iid, inbound_id=in_id)


async def respond(phone: str, text: str, *, interactive_id: str = "", inbound_id: int | None = None,
                  after_ready: bool = False) -> None:
    """Answer one (already stored) inbound message and send the reply message(s). Never silent:
    any failure is logged and the patient gets a safe fallback with buttons."""
    try:
        await _respond(phone, text, interactive_id=interactive_id, inbound_id=inbound_id, after_ready=after_ready)
    except Exception as e:  # noqa: BLE001 - last line of defence for "every message gets a reply"
        log.exception("turn failed for %s", mask_phone(phone))
        record_error("turn", f"{type(e).__name__}: {str(e)[:200]}")
        await send_fallback(phone)


async def send_fallback(phone: str) -> None:
    from app import flow
    from app.ai import replies as R
    try:
        lang = flow.patient_lang(phone)
    except Exception:  # noqa: BLE001 - the database itself may be the failure
        lang = "en"
    out = R.fallback(lang)
    try:
        await flow.send_out(phone, out)
    except Exception:  # noqa: BLE001 - window check needs the DB: plain text still goes out
        await get_client().send_text(phone, out.text)
    try:
        memory.save_message(phone, "out", out.text, meta={"kind": "fallback", "intent": "fallback"})
    except Exception:  # noqa: BLE001
        log.warning("could not store fallback reply for %s", mask_phone(phone))


async def _respond(phone: str, text: str, *, interactive_id: str = "", inbound_id: int | None = None,
                   after_ready: bool = False) -> None:
    from app import flow
    from app.ai import replies as R
    client = get_client()
    ans = await answer_message(phone, text, inbound_id=inbound_id, interactive_id=interactive_id)
    if ans.handoff and ans.intent != "talk_to_human":  # the AI noticed a request for a person
        from app import alerts
        await alerts.alert("human", phone, reason=text[:200])
    if ans.silent:
        log.info("no reply for %s (%s)", mask_phone(phone), ",".join(ans.events))
        return
    if ans.send_pdf:
        rep = flow.load(ans.send_pdf) or {}
        from app.delivery import report_filename
        lang = ans.language if ans.language in flow.PDF_CAPTION else "en"
        r = await client.send_document(phone, ans.send_pdf, report_filename(rep.get("report_date")),
                                       flow.PDF_CAPTION[lang].format(lab=settings.lab_name))
        memory.save_message(phone, "out", f"[PDF report {ans.send_pdf}]",
                            meta={"kind": "document", "outbox_id": r.outbox_id})
        return
    parts = [p for p in (ans.parts or [ans.reply]) if p.strip()]
    if not parts:  # a reply must never be empty
        await send_fallback(phone)
        return
    for i, part in enumerate(parts):
        last = i == len(parts) - 1
        out = R.Out(part, ans.buttons if last else [], ans.list_button if last else "",
                    ans.sections if last else [])
        res = await flow.send_out(phone, out)
        memory.save_message(phone, "out", part, meta={
            "handoff": ans.handoff, "language": ans.language, "used_tests": ans.used_tests,
            "events": ans.events, "intent": ans.intent, "after_ready": after_ready,
            "disclaimer": "disclaimer" in ans.events and last, "disclaimer_report": ans.disclaimer_report if last else None,
            "buttons": [b[0] for b in out.buttons], "outbox_id": res.outbox_id})
    log.info("replied to %s (intent=%s, parts=%d, events=%s)", mask_phone(phone), ans.intent or "-", len(parts),
             ",".join(ans.events) or "-")
