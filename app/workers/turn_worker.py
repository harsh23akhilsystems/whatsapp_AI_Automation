"""One turn = one person's burst of messages, handled in order. Orchestration only:
mark read + typing, store inbound, deliver a waiting report, then answer each group of messages."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from app import consent
from app.ai import guardrails as G
from app.ai import memory
from app.ai.answer import MEDIA_REPLY, bot_paused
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


def _group(stored: list[tuple[str, str, str, int]], arrived: list[float]) -> list[Group]:
    groups: list[Group] = []
    for (body, iid, _mtype, in_id), at in zip(stored, arrived, strict=True):
        if not body and not iid:
            groups.append(Group("", "", in_id, media_only=True, received_at=at))
        elif iid or not groups or groups[-1].interactive_id or groups[-1].media_only:
            groups.append(Group(body, iid, in_id, received_at=at))
        else:  # merge texts sent in a burst: "mera cholestrol high h ya low" + "non- hdl cholesterol kitna h"
            groups[-1] = Group(groups[-1].text + "\n" + body, "", in_id, received_at=at)
    return groups


def _store_inbound(phone: str, batch: list[Inbound]) -> list[tuple[str, str, str, int]]:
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
        out.append((body, iid, mtype, in_id))
    return out


async def _consent_reply(phone: str, text: str) -> None:
    from app import flow
    kind = consent.keyword(text)
    consent.record(phone, "out" if kind == "stop" else "in", source="whatsapp_keyword")
    msg = consent.reply(kind, flow.patient_lang(phone))
    await get_client().send_text(phone, msg)
    memory.save_message(phone, "out", msg, meta={"kind": f"consent_{kind}"})


def _plan(phone: str, g: Group, flushed: bool) -> str:
    """What to do with one group: media | staff | summary_was_answer | answer."""
    from app.understanding.understanding_service import quick_intent
    if g.media_only:
        return "media"
    if bot_paused(phone) and not G.is_emergency(g.text):
        log.info("staff are handling %s: message stored only", mask_phone(phone))
        return "staff"
    if flushed and quick_intent(g.text, g.interactive_id) in ("greeting_thanks", "get_report", "report_overview"):
        return "summary_was_answer"  # e.g. "Explain my report" on the template: the summary card is the answer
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
        try:
            if plan == "media":
                await get_client().send_text(phone, MEDIA_REPLY)
                memory.save_message(phone, "out", MEDIA_REPLY, meta={"kind": "media_reply"})
            elif plan == "answer":
                await deliver(phone, await jobs[i], g.text)
            elif plan == "consent":
                await _consent_reply(phone, g.text)
            results.append("answered" if plan == "answer" else plan)
        except Exception as e:  # noqa: BLE001 - every message gets a reply
            log.exception("answer failed for %s", mask_phone(phone))
            record_error("turn", f"{type(e).__name__}: {str(e)[:200]}")
            await send_fallback(phone)
            results.append("fallback")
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
        finally:
            for item in batch:
                await asyncio.to_thread(_store.done, item.message.get("id", ""))
    trace.finish(messages=len(batch), results=results)
