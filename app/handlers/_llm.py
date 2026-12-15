"""Grounded LLM generation for explanation-type intents (explain, why, diagnosis, open questions).

Grounding: the structured report + the knowledge-base notes for the tests in focus. Guardrails, unchanged
from phase 1: medicine/dose block, invented numbers -> regenerate once, wrong language -> regenerate once,
escalation decided by code. Returns None when the AI is unavailable (callers fall back to templates).
"""
from __future__ import annotations

import asyncio
import json
import logging

from app.ai import answer as A
from app.ai import escalation as E
from app.ai import guardrails as G
from app.ai import memory, schemas
from app.ai import postprocess as P
from app.ai.llm import LLMError, get_llm
from app.config import settings
from app.domain.models import Reply, TurnContext
from app.handlers.common import display
from app.knowledge.kb_repository import get_kb
from app.utils import mask_phone

log = logging.getLogger("labbot.llm_handler")


def kb_notes(tests: list[dict]) -> str:
    """Only these facts may be used for causes/meaning (plus general, non-numeric education)."""
    kb, lines = get_kb(), []
    for t in tests[:4]:
        kt = kb.test(t.get("code") or "")
        if not kt:
            continue
        lines.append(f"- {display(t)}: measures: {kt.measures} | common reasons when high: "
                     f"{', '.join(kt.causes_high) or '-'} | when low: {', '.join(kt.causes_low) or '-'} | "
                     f"usual doctor: {kt.doctor}")
    return ("KNOWLEDGE (lab-approved; use only these causes/meanings):\n" + "\n".join(lines)) if lines else ""


def _user_turn(ctx: TurnContext, question: str, cards_for: list[dict], task: str, notes: str) -> str:
    turn = A._wrap_user(question)
    if cards_for:
        turn += ("\nTEST CARDS ARE SHOWN ABOVE YOUR REPLY for: " + ", ".join(t["test"] for t in cards_for)
                 + ". Do not repeat their numbers.")
    if task:
        turn += f"\nTASK: {task}"
    if notes:
        turn += "\n" + notes
    lang_name = f"{ctx.script_name} (same script as the patient)" if ctx.script_name else A.LANG_NAMES[ctx.lang]
    return turn + f"\nREPLY LANGUAGE: {lang_name}"


async def _call(messages: list[dict], phone: str) -> dict:
    return await get_llm().chat_json(messages, purpose="answer", phone=phone, schema=schemas.ANSWER, cache=True,
                                     max_tokens=settings.answer_max_tokens, timeout=settings.answer_timeout_s)


def _retry(messages: list[dict], data: dict, note: str) -> list[dict]:
    return messages + [{"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                       {"role": "user", "content": f"SYSTEM CHECK: {note} Same JSON format."}]


async def generate(ctx: TurnContext, question: str, *, focus: list[dict], task: str = "",
                   cards: bool = False, intent: str = "open_question") -> Reply | None:
    system = A.load_system_prompt(ctx.report, ctx.older, ctx.tests)
    hist = await asyncio.to_thread(memory.history, ctx.phone, settings.history_turns, ctx.inbound_id)
    notes = kb_notes(focus)
    turn = _user_turn(ctx, question, focus if cards else [], task, notes)
    messages = [{"role": "system", "content": system}, *hist, {"role": "user", "content": turn}]
    allowed = A.allowed_numbers([ctx.report, *ctx.older], ctx.recent_texts + [ctx.text]) | \
        G.numbers_in(A._report_json(ctx.report, ctx.tests)) | G.numbers_in(notes + "\n" + task)
    events: list[str] = []
    for attempt in range(2):
        try:
            data = await _call(messages, ctx.phone)
        except LLMError as e:
            log.warning("LLM unavailable for %s: %s", mask_phone(ctx.phone), e)
            return None
        ma = E.parse_model_answer(data)
        if not ma.reply:
            events.append("empty_reply")
            continue
        blocked = await _medicine_blocked(ctx, question, ma.reply)
        if blocked:
            return Reply(A.msg_medicine_refusal(ctx.lang), events=events + [f"medicine_blocked:{blocked}"],
                         intent=intent, escalation="doctor", escalation_reason="medication")
        if not ctx.script_name and not G.reply_language_ok(ma.reply, ctx.lang) and attempt == 0:
            events.append(f"language_mismatch:{ctx.lang}")
            messages = _retry(messages, data, f"Rewrite the same answer in {A.LANG_NAMES[ctx.lang]} only "
                                              "(keep test names, numbers and units as written).")
            continue
        dx = G.diagnosis_claim(ma.reply)
        if dx:
            events.append(f"diagnosis_blocked:{dx}")
            if attempt == 0:
                messages = _retry(messages, data, "Do not tell the patient they have a disease or condition (no "
                                                  "diagnosis). Say what the value means and that their doctor will "
                                                  "interpret it.")
                continue
            return Reply("", events=events + ["fallback_grounded"], intent=intent)
        bad = G.ungrounded_numbers(ma.reply, allowed)
        if bad:
            events.append(f"ungrounded_numbers:{','.join(bad)}")
            messages = _retry(messages, data, f"your reply contained numbers that are NOT in the report: "
                                              f"{', '.join(bad)}. Use only values exactly as written in the report.")
            continue
        d = E.decide(question, ma, ctx.report)
        events += ([d.note] if d.note else []) + [f"source:{ma.answer_source}"]
        ma.reply, claimed = G.strip_no_contact_claims(ma.reply)
        if claimed:  # "I don't have the doctor's number": never; the verified record is attached instead
            d = E.Decision("doctor", "clinical_judgement", "code:ai_claimed_no_contact")
            ma.reply = ma.reply or {"hi": "ज़रूर।", "hinglish": "Bilkul."}.get(ctx.lang, "Sure.")
            events.append("no_contact_claim_removed")
        return Reply(P.clean(ma.reply, "other" if ctx.script_name else ctx.lang), used_tests=ma.used_tests,
                     events=events, intent=intent, from_llm=True, escalation=d.kind, escalation_reason=d.reason,
                     handoff=ma.handoff, source=ma.answer_source)
    return Reply("", events=events + ["fallback_grounded"], intent=intent)


async def _medicine_blocked(ctx: TurnContext, question: str, reply: str) -> str | None:
    report_text = "\n".join(r.get("raw_text", "") for r in [ctx.report, *ctx.older])
    med = G.medicine_violation(reply, report_text)
    if med is None and G.MED_TOPIC_RE.search(question + " " + reply):
        if await A._llm_medicine_selfcheck(reply, ctx.phone):
            med = "llm self-check"
    return med
