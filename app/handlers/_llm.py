"""Grounded LLM generation for explanation-type intents (explain, why, diagnosis, open questions).

Grounding: the structured report + the knowledge-base notes for the tests in focus. Guardrails, unchanged
from phase 1: medicine/dose block, invented numbers -> regenerate once, wrong language -> regenerate once,
escalation decided by code. Returns None when the AI is unavailable (callers fall back to templates).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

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
from app.reports import catalog as C
from app.utils import mask_phone

log = logging.getLogger("labbot.llm_handler")
CARD_CHARS = 150  # room for the value card shown above the AI text


def kb_notes(tests: list[dict]) -> str:
    """Only these facts may be used for causes/meaning (plus general, non-numeric education)."""
    kb, lines = get_kb(), []
    for t in tests[:4]:
        kt = kb.test(t.get("code") or "")
        if not kt:
            continue
        causes = {"high": kt.causes_high, "low": kt.causes_low}.get(t["status"]) or []
        lines.append(f"- {display(t)}: {kt.measures}"
                     + (f" Common reasons when {t['status']}: {', '.join(causes)}." if causes else ""))
    return ("KNOWLEDGE (use only these causes/meanings):\n" + "\n".join(lines)) if lines else ""


def _user_turn(ctx: TurnContext, question: str, cards_for: list[dict], task: str, notes: str, data: str) -> str:
    turn = A._wrap_user(question) + "\n" + data
    if cards_for:
        turn += "\nCARD SHOWN ABOVE YOUR REPLY for: " + ", ".join(t["test"] for t in cards_for)
    if task:
        turn += f"\nTASK: {task}"
    if notes:
        turn += "\n" + notes
    lang_name = f"{ctx.script_name} (same script as the patient)" if ctx.script_name else A.LANG_NAMES[ctx.lang]
    return turn + f"\nREPLY LANGUAGE: {lang_name}"


async def _call(messages: list[dict], phone: str) -> dict:
    return await get_llm().chat_json(messages, purpose="answer", phone=phone, schema=schemas.ANSWER, cache=True,
                                     model=settings.llm_explain_model,
                                     max_tokens=settings.answer_max_tokens, timeout=settings.answer_timeout_s)


def _retry(messages: list[dict], data: dict, note: str) -> list[dict]:
    return messages + [{"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                       {"role": "user", "content": f"SYSTEM CHECK: {note} Same JSON format."}]


async def generate(ctx: TurnContext, question: str, *, focus: list[dict], task: str = "",
                   cards: bool = False, intent: str = "open_question", chunks: list[dict] | None = None) -> Reply | None:
    system = A.load_system_prompt()
    data_block = A.report_block(ctx.report, focus, ctx.tests)
    multi = bool(ctx.extra.get("scope"))
    turns = min(settings.history_turns, 3) if multi else settings.history_turns
    hist = await asyncio.to_thread(memory.history, ctx.phone, turns, ctx.inbound_id)
    notes = kb_notes(focus or A.prompt_tests([], ctx.tests)[:2])
    turn = _user_turn(ctx, question, focus if cards else [], task, notes, data_block)
    if multi:
        from app.rag import answer as RA
        from app.rag.chunk import tokens
        if chunks is None:
            chunks = await RA.context_chunks(ctx, question, focus)
        used = tokens(turn) + sum(tokens(m["content"]) for m in hist)
        extra = RA.fit(chunks, settings.rag_context_tokens - used - 30)
        turn += f"\n{extra}" if extra else ""
    messages = [{"role": "system", "content": system}, *hist, {"role": "user", "content": turn}]
    allowed = A.allowed_numbers([ctx.report, *ctx.older], ctx.recent_texts + [ctx.text]) | \
        G.numbers_in(A._report_json(ctx.report, ctx.tests)) | G.numbers_in(notes + "\n" + task)
    # not data_block: its report date and counts would let an invented "12 ng/mL" through
    counts = "|".join(str(n) for n in set(C.counts(ctx.tests).values()))
    real_counts = re.compile(rf"(?<![\d.])({counts})\s+(tests?|results?)\b", re.I)  # "15 tests" is not a lab value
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
        bad = G.ungrounded_numbers(real_counts.sub("", ma.reply), allowed)
        if bad:
            events.append(f"ungrounded_numbers:{','.join(bad)}")
            messages = _retry(messages, data, f"your reply contained numbers that are NOT in the report: "
                                              f"{', '.join(bad)}. Use only values exactly as written in the report.")
            continue
        ma.used_tests = [t["test"] for t in focus]
        d = E.decide(question, ma, ctx.report)
        events += ([d.note] if d.note else []) + [f"source:{ma.answer_source}"]
        ma.reply, claimed = G.strip_no_contact_claims(ma.reply)
        if claimed:  # "I don't have the doctor's number": never; the verified record is attached instead
            d = E.Decision("doctor", "clinical_judgement", "code:ai_claimed_no_contact")
            ma.reply = ma.reply or {"hi": "ज़रूर।", "hinglish": "Bilkul."}.get(ctx.lang, "Sure.")
            events.append("no_contact_claim_removed")
        text = G.truncate(P.clean(ma.reply, "other" if ctx.script_name else ctx.lang),
                          settings.max_reply_chars - (CARD_CHARS if cards else 0))
        return Reply(text, used_tests=[t["test"] for t in focus],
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
