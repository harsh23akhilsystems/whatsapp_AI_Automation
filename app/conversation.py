"""Inbound webhook payload processing (runs in a background task)."""
from __future__ import annotations

import asyncio
import logging

from app import db
from app.ai import memory
from app.ai.answer import answer_message
from app.config import settings
from app.db import utcnow
from app.infra.executors import run_webhook_io
from app.infra.idempotency import MongoIdempotencyStore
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


_store = MongoIdempotencyStore()


def _touch_patient(phone: str, profile_name: str | None) -> None:
    now = utcnow()
    db.col("patients").update_one({"_id": phone}, {"$set": {"last_inbound_at": now},
                                                  "$setOnInsert": {"name": profile_name, "created_at": now}},
                                  upsert=True)


async def process_payload(payload: dict) -> list[str]:
    """Called by the webhook: apply status updates, then claim each new message (idempotent, stored
    durably) and put it on the turn queue. Returns the phones that got new messages. No LLM work here."""
    from app.infra.queue import Inbound, get_queue
    phones: list[str] = []
    try:
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                if value.get("statuses"):
                    await run_webhook_io(_apply_statuses, value["statuses"])
                    from app.delivery import on_send_failed
                    for st in value["statuses"]:
                        if st.get("status") == "failed":
                            await on_send_failed(st.get("id", ""))
                contacts = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
                for msg in value.get("messages") or []:
                    phone, wa_id = str(msg.get("from", "")), msg.get("id")
                    if not wa_id or not is_valid_phone(phone):
                        continue
                    if not await run_webhook_io(_store.claim, wa_id, {"msg": msg, "name": contacts.get(phone)}):
                        log.info("duplicate message %s ignored", wa_id[-8:])
                        continue
                    get_queue().enqueue(Inbound(phone, msg, contacts.get(phone)))
                    phones.append(phone)
    except Exception as e:  # noqa: BLE001 - never crash the webhook
        log.exception("webhook processing failed")
        record_error("webhook", f"{type(e).__name__}: {str(e)[:300]}")
    return phones


def _apply_statuses(statuses: list[dict]) -> None:
    for st in statuses:
        errs = st.get("errors") or []
        err = "; ".join(f"{e.get('code')}: {e.get('title')}" for e in errs) or None
        apply_status_update(st.get("id", ""), st.get("status", ""), err)
        if st.get("status") == "failed":
            record_error("meta_status", f"message to {mask_phone(st.get('recipient_id'))} failed: {err}")


def requeue_unfinished() -> int:
    """After a restart: messages that were stored but not answered go back on the queue."""
    from app.infra.queue import Inbound, get_queue
    events = _store.unfinished()
    for ev in events:
        msg = ev.get("msg") or {}
        get_queue().enqueue(Inbound(str(msg.get("from", "")), msg, ev.get("name")))
    return len(events)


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
    ans = await answer_message(phone, text, inbound_id=inbound_id, interactive_id=interactive_id)
    await deliver(phone, ans, text, after_ready=after_ready)


def _queue_review(phone: str, ans, outbox_id: int) -> None:  # noqa: ANN001
    from app.safety import review
    from_ai = any(e.startswith("source:") for e in ans.events)
    events = list(ans.events) + (["critical"] if "critical_discussed" in ans.events else [])
    review.queue(phone, review.reason_for(events, from_ai), outbox_id=outbox_id, intent=ans.intent)


def kb_version() -> str:
    from app.knowledge.kb_repository import get_kb
    return str(getattr(get_kb(), "version", "") or "")


async def deliver(phone: str, ans, text: str, after_ready: bool = False) -> None:  # noqa: ANN001 - Answer (import cycle)
    """Send a prepared answer (PDF, or text parts + buttons on the last part) and store it."""
    from app import flow
    from app.ai import replies as R
    client = get_client()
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
        if "data_erased" in ans.events:  # nothing about this number is stored again
            continue
        if last:
            _queue_review(phone, ans, res.outbox_id)
        memory.save_message(phone, "out", part, meta={
            "handoff": ans.handoff, "language": ans.language, "used_tests": ans.used_tests,
            "events": ans.events, "intent": ans.intent, "after_ready": after_ready,
            "disclaimer": "disclaimer" in ans.events and last, "disclaimer_report": ans.disclaimer_report if last else None,
            "buttons": [b[0] for b in out.buttons], "outbox_id": res.outbox_id,
            "population_note": ans.population_note if last else "", "tokens": ans.tokens if last else {}, "rag": ans.rag if last else {},
            "prompt_version": settings.prompt_version, "kb_version": kb_version()})
    tk = ans.tokens or {}
    if ans.rag:
        log.info("reports store: tools=%s scores=%s took=%dms", ",".join(ans.rag["tools"]), ans.rag["scores"], ans.rag["ms"])
    log.info("replied to %s (intent=%s, parts=%d, tokens=%d [in %d, out %d, cached %d, calls %d], events=%s)",
             mask_phone(phone), ans.intent or "-", len(parts), tk.get("input", 0) + tk.get("output", 0),
             tk.get("input", 0), tk.get("output", 0), tk.get("cached", 0), tk.get("calls", 0),
             ",".join(ans.events) or "-")
