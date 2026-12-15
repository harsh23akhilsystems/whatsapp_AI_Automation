"""One turn = one person's burst of messages, handled in order. Orchestration only:
mark read + typing, store inbound, deliver a waiting report, then answer each group of messages."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from app import consent, db
from app.ai import guardrails as G
from app.ai import memory
from app.ai.answer import bot_paused
from app.infra.idempotency import MongoIdempotencyStore
from app.infra.queue import Inbound
from app.infra.timing import Trace
from app.utils import mask_phone, record_error
from app.whatsapp.client import get_client

log = logging.getLogger("labbot.worker")
_store = MongoIdempotencyStore()


@dataclass
class Group:
    """Consecutive text messages merged into one question turn; a button/list tap is its own group."""
    text: str
    interactive_id: str
    inbound_id: int
    media_only: bool = False
    received_at: float = 0.0     # monotonic time the last message of the group arrived
    message: dict | None = None  # the raw message of a non-text group
    merged_ids: tuple[int, ...] = ()  # earlier messages answered by this group's reply


Stored = tuple[str, str, str, int, dict]


def _group(stored: list[Stored], arrived: list[float]) -> list[Group]:
    groups: list[Group] = []
    for (body, iid, _mtype, in_id, msg), at in zip(stored, arrived, strict=True):
        if not body and not iid:
            groups.append(Group("", "", in_id, media_only=True, received_at=at, message=msg))
        elif iid or not groups or groups[-1].interactive_id or groups[-1].media_only:
            groups.append(Group(body, iid, in_id, received_at=at))
        else:  # merge texts sent in a burst: "mera cholestrol high h ya low" + "non- hdl cholesterol kitna h"
            prev = groups[-1]
            groups[-1] = Group(prev.text + "\n" + body, "", in_id, received_at=at,
                               merged_ids=(*prev.merged_ids, prev.inbound_id))
    return groups


def _mark(g: Group, outcome: str) -> None:
    """Reply guarantee: every inbound message ends with an outcome (checked by reply_watchdog)."""
    now = db.utcnow()
    if g.merged_ids:
        db.col("messages").update_many({"_id": {"$in": list(g.merged_ids)}},
                                       {"$set": {"outcome": "merged", "outcome_at": now}, "$unset": {"pending_reply": ""}})
    db.col("messages").update_one({"_id": g.inbound_id},
                                  {"$set": {"outcome": outcome, "outcome_at": now}, "$unset": {"pending_reply": ""}})


def _store_inbound(phone: str, batch: list[Inbound]) -> list[Stored]:
    from app.conversation import _parse_inbound, _touch_patient
    _touch_patient(phone, batch[-1].profile_name)  # opens the 24h window
    out = []
    for item in batch:
        body, iid, mtype = _parse_inbound(item.message)
        wa_id = item.message.get("id")
        if not body and not iid:
            in_id = memory.save_message(phone, "in", f"[{mtype}]", msg_type=mtype or "unknown", wa_message_id=wa_id)
        else:
            in_id = memory.save_message(phone, "in", body or iid, msg_type="text", wa_message_id=wa_id,
                                        meta={"interactive_id": iid} if iid else None)
        db.col("messages").update_one({"_id": in_id}, {"$set": {"pending_reply": True}})
        out.append((body, iid, mtype, in_id, item.message))
    return out


async def _non_text(phone: str, g: Group) -> str:
    """Voice / photo / PDF / sticker / reaction / location / ... Returns the outcome."""
    from app import flow
    from app.ai.answer import answer_message
    from app.conversation import deliver
    from app.inbound import non_text
    lang = await asyncio.to_thread(flow.patient_lang, phone)
    out = await non_text.handle(phone, g.message or {}, lang)
    if out.status == "as_text":  # e.g. a transcribed voice note
        await deliver(phone, await answer_message(phone, out.as_text, inbound_id=g.inbound_id), out.as_text)
        return "replied"
    await non_text.send(phone, out)
    return "ignored" if out.status == "ignored" else "replied"


async def _consent_reply(phone: str, text: str) -> None:
    from app import flow
    kind = consent.keyword(text)
    consent.record(phone, "out" if kind == "stop" else "in", source="whatsapp_keyword")
    msg = consent.reply(kind, flow.patient_lang(phone))
    await get_client().send_text(phone, msg)
    memory.save_message(phone, "out", msg, meta={"kind": f"consent_{kind}"})


async def _rate_notice(phone: str) -> None:
    from app import flow
    from app.privacy import ratelimit
    if not await asyncio.to_thread(ratelimit.should_notify, phone):
        return
    msg = ratelimit.notice(flow.patient_lang(phone))
    await get_client().send_text(phone, msg)
    memory.save_message(phone, "out", msg, meta={"kind": "rate_limited"})


SUMMARY_GRACE_S = 120


def _is_thanks(text: str) -> bool:
    from app.handlers.greeting_thanks import THANKS
    from app.understanding.normalizer import normalize
    return normalize(text) in {normalize(x) for x in THANKS}


def _summary_just_sent(phone: str) -> bool:
    """The report card was the bot's last message, less than SUMMARY_GRACE_S ago."""
    last = db.col("messages").find_one({"phone": phone, "direction": "out"}, {"meta.kind": 1, "created_at": 1},
                                       sort=[("_id", -1)])
    if not last or (last.get("meta") or {}).get("kind") != "report_ready":
        return False
    return (db.utcnow() - last["created_at"]).total_seconds() < SUMMARY_GRACE_S


def _plan(phone: str, g: Group, flushed: bool) -> str:
    """What to do with one group: media | staff | summary_was_answer | answer."""
    from app.privacy import ratelimit
    from app.understanding.understanding_service import quick_intent
    if ratelimit.over_limit(phone) and not G.is_emergency(g.text):
        return "rate_limited"
    if g.media_only:
        return "media"
    if bot_paused(phone) and not G.is_emergency(g.text):
        log.info("staff are handling %s: message stored only", mask_phone(phone))
        return "staff"
    small = quick_intent(g.text, g.interactive_id)
    if flushed and small in ("greeting_thanks", "get_report", "report_overview"):
        return "summary_was_answer"  # e.g. "Explain my report" on the template: the summary card is the answer
    if small == "greeting_thanks" and not _is_thanks(g.text) and _summary_just_sent(phone):
        return "summary_was_answer"  # "hii" right after the card (which already greets): nothing extra
    if consent.keyword(g.text):
        return "consent"
    return "answer"


async def _answer_groups(phone: str, groups: list[Group], flushed: bool, trace: Trace) -> list[str]:
    """All answers of a turn are prepared at the same time (AI calls overlap), then sent in order."""
    from app.ai.answer import answer_message
    from app.conversation import deliver, send_fallback
    plans = [await asyncio.to_thread(_plan, phone, g, flushed) for g in groups]
    jobs = {i: asyncio.create_task(answer_message(phone, g.text, inbound_id=g.inbound_id,
                                                  interactive_id=g.interactive_id))
            for i, (g, p) in enumerate(zip(groups, plans, strict=True)) if p == "answer"}
    results: list[str] = []
    for i, (g, plan) in enumerate(zip(groups, plans, strict=True)):
        outcome = {"staff": "staff", "summary_was_answer": "replied"}.get(plan, "replied")
        try:
            if plan == "media":
                outcome = await _non_text(phone, g)
            elif plan == "answer":
                await deliver(phone, await jobs[i], g.text)
            elif plan == "consent":
                await _consent_reply(phone, g.text)
            elif plan == "rate_limited":
                outcome = "merged"  # one notice covers the burst
                await _rate_notice(phone)
            results.append("answered" if plan == "answer" else plan)
        except Exception as e:  # noqa: BLE001 - every message gets a reply
            log.exception("answer failed for %s", mask_phone(phone))
            record_error("turn", f"{type(e).__name__}: {str(e)[:200]}")
            await send_fallback(phone)
            results.append("fallback")
            outcome = "fallback"
        await asyncio.to_thread(_mark, g, outcome)
        trace.reply_ms.append(round((time.monotonic() - g.received_at) * 1000, 1))
    return results


async def run_turn(phone: str, batch: list[Inbound]) -> None:
    from app import flow
    from app.conversation import _phone_lock, send_fallback
    trace = Trace(mask_phone(phone), min(i.received_at for i in batch))
    client = get_client()
    results: list[str] = []
    async with _phone_lock(phone):
        try:
            last_id = batch[-1].message.get("id", "")
            with trace.stage("ack"):  # blue ticks + "typing…" as soon as the job starts
                await client.mark_read(last_id, typing=True)
            with trace.stage("load"):
                stored = await asyncio.to_thread(_store_inbound, phone, batch)
                flushed = await flow.flush_for(phone)
            with trace.stage("answer"):
                results += await _answer_groups(phone, _group(stored, [i.received_at for i in batch]), flushed, trace)
        except Exception:  # noqa: BLE001 - every message gets a reply
            log.exception("turn crashed for %s", mask_phone(phone))
            await send_fallback(phone)
            results.append("fallback")
            from app.inbound.guarantee import close_open
            await asyncio.to_thread(close_open, phone, "fallback")
        finally:
            for item in batch:
                await asyncio.to_thread(_store.done, item.message.get("id", ""))
    trace.finish(messages=len(batch), results=results)
