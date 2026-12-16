"""Answering engine: one reply (one or more WhatsApp messages) for one inbound message.

  emergency / talk-to-lab (code, never depends on the LLM)
  -> THIS phone's reports -> report still processing? (wait note once; the question is answered when ready)
  -> needs review? (polite note)
  -> understanding (app/understanding: questions + tests, multilingual, typo-tolerant)
  -> one handler per intent (app/handlers): lookups, ranges, trends, diet, doctor... built by code from the
     structured report + reviewed knowledge base; explanations by the LLM over the structured values only
  -> composer merges the answers of one turn
  -> guardrails (medicine, invented numbers, language; regenerate once) -> post-processing
     (no page/internal words, WhatsApp format, split <= 700 chars) -> verified contacts by code.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta

from app import alerts, audit, db
from app.ai import escalation as E
from app.ai import guardrails as G
from app.ai import memory, schemas
from app.ai import postprocess as P
from app.ai import replies as R
from app.ai.llm import LLMError, get_llm, start_turn
from app.composer.formatter import merge
from app.config import BASE_DIR, settings
from app.domain.models import TurnContext
from app.privacy import erase, family, verify
from app.reports import catalog as C

log = logging.getLogger("labbot.answer")


@dataclass
class Answer:
    reply: str
    handoff: bool = False
    language: str = "en"
    used_tests: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)  # guardrail events, for logs/tests/admin
    escalation: str = "none"        # none | lab | doctor: which verified contact ends the reply
    escalation_reason: str = "none"
    buttons: list = field(default_factory=list)      # reply buttons on the last message: (id, title)
    list_button: str = ""                            # list message on the last message
    sections: list = field(default_factory=list)
    parts: list[str] = field(default_factory=list)   # the reply split into WhatsApp messages
    send_pdf: str | None = None                      # report_id whose PDF should be sent
    silent: bool = False                             # nothing to send (2nd message while processing)
    intent: str = ""
    disclaimer_report: str | None = None
    population_note: str = ""                        # "<report_id>:child|pregnancy" once shown
    rag: dict = field(default_factory=dict)          # tools, scores, timings of the multi-report store (log only)
    tokens: dict[str, int] = field(default_factory=dict)  # AI tokens this reply used (empty/0 = built by code)


# ------------------------------------------------------------ fixed texts ---

def _t(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


def msg_no_report(lang: str) -> str:
    lab = settings.lab_name
    return _t(lang,
              f"I couldn't find a report for this number. Please contact {lab}.",
              f"मुझे इस नंबर के लिए कोई रिपोर्ट नहीं मिली। कृपया {lab} से संपर्क करें।",
              f"Is number ke liye mujhe koi report nahi mili. Please {lab} se contact karein.")


def msg_emergency(lang: str) -> str:
    return E.emergency_lines(lang)


def msg_medicine_refusal(lang: str) -> str:
    return _t(lang,
              "I'm sorry, I can't suggest any medicine or dose. Only your doctor can decide that after "
              "seeing your report. Please show this report to your doctor.",
              "माफ़ कीजिए, मैं कोई दवा या खुराक नहीं बता सकता। यह आपकी रिपोर्ट देखकर सिर्फ़ आपके डॉक्टर तय "
              "कर सकते हैं। कृपया यह रिपोर्ट अपने डॉक्टर को दिखाएँ।",
              "Sorry, main koi medicine ya dose suggest nahi kar sakta. Yeh sirf aapke doctor report dekh kar "
              "decide kar sakte hain. Please yeh report apne doctor ko dikhayein.")


def msg_try_again(lang: str) -> str:
    return _t(lang, "Sorry, I'm having trouble right now. Please try again in a minute.",
              "माफ़ कीजिए, अभी कुछ दिक्कत है। कृपया एक मिनट बाद फिर से कोशिश करें।",
              "Sorry, abhi thodi problem hai. Please ek minute baad dobara try karein.")


def msg_handoff(lang: str, already_open: bool = False) -> str:
    if already_open:
        return _t(lang,
                  f"Your request is already noted, and a {settings.lab_name} team member will call or message you "
                  "on this number as soon as possible. Meanwhile, I can answer questions about your report here. "
                  "If you feel unwell right now, please go to the nearest hospital.",
                  f"आपका अनुरोध पहले ही दर्ज हो चुका है। {settings.lab_name} की टीम जल्द से जल्द इस नंबर पर आपसे "
                  "संपर्क करेगी। तब तक मैं यहाँ आपकी रिपोर्ट के सवालों का जवाब दे सकता हूँ। अगर अभी तबीयत खराब लगे "
                  "तो नज़दीकी अस्पताल जाएँ।",
                  f"Aapki request pehle hi note ho chuki hai. {settings.lab_name} team jaldi se jaldi is number par "
                  "aapse contact karegi. Tab tak main yahan aapki report ke sawalon ka jawab de sakta hoon. "
                  "Agar abhi tabiyat kharab lage to nearest hospital jaayein.")
    return _t(lang,
              f"Sure. I've asked the {settings.lab_name} team to contact you on this number. Meanwhile, you can "
              "ask me anything about your report here.",
              f"ज़रूर। मैंने {settings.lab_name} की टीम को इस नंबर पर आपसे संपर्क करने के लिए कह दिया है। तब तक आप "
              "अपनी रिपोर्ट के बारे में यहाँ कुछ भी पूछ सकते हैं।",
              f"Zaroor. Maine {settings.lab_name} team ko is number par aapse contact karne ke liye bol diya hai. "
              "Tab tak aap apni report ke baare mein yahan kuch bhi pooch sakte hain.")


def handoff_open(phone: str) -> bool:
    return db.col("handoffs").find_one({"phone": phone, "resolved": False}, {"_id": 1}) is not None




def msg_help() -> str:
    return (f"Hi! I'm the {settings.lab_name} report assistant. You can ask about your report, e.g.\n"
            "• Is my sugar normal?\n• What does high LDL mean?\n\n"
            "Commands:\n• summary – simple summary of your latest report\n"
            "• old reports – list your earlier reports\n• human – talk to our team\n• help – this message\n"
            "Hindi aur Hinglish mein bhi pooch sakte hain.")


# ---------------------------------------------------------------- reports ---

def load_reports(phone: str, limit: int = 3) -> list[dict]:
    """Reports for THIS phone only, newest first. Never takes a phone/report id from user text."""
    rows = db.col("reports").find({"phone": phone}, db.NO_PDF).sort([("report_date", -1), ("created_at", -1)]).limit(limit)
    return [dict(report_id=r["report_id"], patient_name=r.get("patient_name"), report_date=r.get("report_date"),
                 raw_text=r.get("raw_text") or "", structured=r.get("structured") or {},
                 parse_status=r.get("parse_status"), extraction=r.get("extraction") or {},
                 patient_dob=r.get("patient_dob"), patient_age=r.get("patient_age"),
                 patient_sex=r.get("patient_sex")) for r in rows if not r.get("erased_at")]


def _report_json(rep: dict, tests: list[dict] | None = None) -> str:
    """Every value of the report, for checking the numbers in an AI reply (never sent to the AI)."""
    rows = []
    for t in tests if tests is not None else C.enrich(rep):
        row = {"test": t["test"], "value": t["value"], "unit": t.get("unit", ""),
               "range": t.get("reference_range", ""), "status": t["status"], "severity": t["severity"]}
        if t.get("previous"):
            row["previous"] = t["previous"]
        if t.get("uncertain"):
            row["uncertain"] = True
        rows.append(row)
    return json.dumps(rows, ensure_ascii=False)


def allowed_numbers(reports: list[dict], user_texts: list[str]) -> set[str]:
    nums: set[str] = set()
    for r in reports:
        nums |= G.numbers_in(r["raw_text"])
        nums |= G.numbers_in(_report_json(r))
        nums |= {n for n in G.numbers_in(r.get("report_date") or "") if len(n) == 4}  # the year only: a day or
        # month (e.g. 12 from 2026-12-09) must not let an invented "12 ng/mL" through
    for t in user_texts:  # the patient may quote a (wrong) number; repeating it to correct it is fine
        nums |= G.numbers_in(t)
    return nums


def grounded_fallback(question: str, tests: list[dict], lang: str = "en") -> str:
    """The asked tests straight from the report, when the AI can't answer. "" if no test was named: an
    unrelated list is never sent (the caller asks what the patient meant)."""
    chosen = C.resolve_tests(question, tests)
    if not chosen:
        return ""
    head = _t(lang, "Here is what your report shows:", "आपकी रिपोर्ट में यह है:", "Aapki report mein yeh hai:")
    return "\n".join([head] + [R.test_line(t, lang) for t in chosen[:6]])


# ---------------------------------------------------------------- prompts ---

MAX_PROMPT_TESTS = 8
_FLAG = {"high": "H", "low": "L", "normal": "N"}


def compact_test(t: dict) -> str:
    """HbA1c|8.1|%|4.0-5.6|H  (plus "|was 7.4 on 2026-06-10" when an earlier report has the test)"""
    rng = re.sub(r"\s*([-–])\s*", r"\1", (t.get("reference_range") or "-").strip())
    line = "|".join([t["test"], str(t.get("value") or ""), t.get("unit") or "", rng, _FLAG.get(t["status"], "?")])
    p = t.get("previous")
    return line + (f"|was {p['value']} on {p.get('date') or 'an earlier report'}" if p else "")


def prompt_tests(focus: list[dict], tests: list[dict]) -> list[dict]:
    """Only what the question needs: the asked tests + their section, abnormal ones first. No test asked (a
    question about overall health): the out-of-range results only. Never the full report."""
    bad_first = sorted(tests, key=lambda t: R.SEV_ORDER[t["severity"]])
    if focus:
        names, cats = {t["test"] for t in focus}, {t["category"] for t in focus}
        rest = [t for t in bad_first if t["category"] in cats and t["test"] not in names]
        return (focus + rest)[:MAX_PROMPT_TESTS]
    return [t for t in bad_first if t["status"] in ("high", "low")][:MAX_PROMPT_TESTS]


def report_block(rep: dict, focus: list[dict], tests: list[dict]) -> str:
    c = C.counts(tests)
    lines = [f"REPORT: {rep.get('report_date') or 'date unknown'}; {c['total']} tests, {c['normal']} normal, "
             f"{c['mild']} slightly out, {c['attention']} need attention", "TESTS:",
             *(compact_test(t) for t in prompt_tests(focus, tests))]
    ex = rep.get("extraction") or {}
    if ex.get("total_pages") and ex.get("status") != "completed":
        lines.append("NOTE: some results may not be listed yet. If asked about one, say the lab team can check it; "
                     "never say the test was not done.")
    return "\n".join(lines)


def load_system_prompt(version: str | None = None) -> str:
    """The same text for every patient, so it can be prompt-cached."""
    version = version or settings.prompt_version
    return (BASE_DIR / "prompts" / f"assistant_{version}.txt").read_text(encoding="utf-8").strip()


def _wrap_user(text: str) -> str:
    clean = re.sub(r"</?patient_message>", "", text, flags=re.I)
    return f"<patient_message>\n{clean}\n</patient_message>"


async def _llm_medicine_selfcheck(reply: str, phone: str) -> bool:
    """True if the LLM judges that the reply recommends a medicine/dose."""
    try:
        res = await get_llm().chat_json([
            {"role": "system", "content": (
                "You are a safety checker. Decide if the ASSISTANT REPLY recommends, names or suggests a specific "
                "medicine, drug, supplement or dose for the patient to take. Refusing, or telling the patient to "
                "ask their doctor about treatment, is NOT a recommendation. General diet/exercise tips are NOT "
                'medicines. Return JSON {"recommends_medicine": true|false}.')},
            {"role": "user", "content": f"ASSISTANT REPLY:\n{reply}"}],
            purpose="medicine_check", phone=phone, effort="low", schema=schemas.MEDICINE_CHECK)
        return bool(res.get("recommends_medicine"))
    except LLMError:
        return False  # keyword check already ran; don't block on checker outage


# ------------------------------------------------------------------- main ---

LANG_NAMES = {"en": "English", "hi": "simple spoken Hindi in Devanagari script",
              "hinglish": "casual Hinglish (Hindi in Roman letters, as typed on WhatsApp)"}
_SCRIPT_LANGS = [("[஀-௿]", "Tamil"), ("[ఀ-౿]", "Telugu"), ("[ঀ-৿]", "Bengali"),
                 ("[઀-૿]", "Gujarati"), ("[ಀ-೿]", "Kannada"), ("[ഀ-ൿ]", "Malayalam"),
                 ("[਀-੿]", "Punjabi (Gurmukhi)")]


def other_script(text: str) -> str:
    """Name of another Indian script in the message (the LLM answers in it), else ""."""
    for rx, name in _SCRIPT_LANGS:
        if len(re.findall(rx, text or "")) >= 3:
            return name
    return ""


def _finalize(phone: str, ans: Answer, *, report_id: str | None = None, report: dict | None = None,
              question: str = "") -> Answer:
    """Add verified contacts (by code), the child / pregnancy range note (once per report) and, for AI
    replies, the one-per-report disclaimer; split."""
    parts = P.split_messages(ans.reply) if ans.reply else []
    tail = []
    if report is not None and ans.language in ("en", "hi", "hinglish"):
        from app.safety import population
        kind, note = population.note(report, question, ans.language)
        if kind and not population.already_shown(phone, report["report_id"], kind):
            tail.append(note)
            ans.population_note = f"{report['report_id']}:{kind}"
            ans.events.append(f"population_note:{kind}")
    contact = E.contact_block(ans.escalation, ans.language, phone, report_id)
    if contact:  # added by code after the AI checks: verified details only, never written by the AI
        tail.append(contact)
        ans.events.append(f"escalation:{ans.escalation}:{ans.escalation_reason}")
    if report_id and not memory.disclaimer_sent_for(phone, report_id):
        tail.append(R.DISCLAIMER_LINE.get(ans.language, R.DISCLAIMER_LINE["en"]))
        ans.events.append("disclaimer")
        ans.disclaimer_report = report_id
    if tail:  # never cut: joined to the last message, or its own message if that one is full
        extra = "\n\n".join(tail)
        if parts and len(parts[-1]) + len(extra) + 2 <= settings.max_message_chars + 250:
            parts[-1] = f"{parts[-1]}\n\n{extra}"
        else:
            parts.append(extra)
    ans.parts = _menu_fits(parts, bool(ans.buttons or ans.sections))
    ans.reply = "\n\n".join(ans.parts)
    return ans


INTERACTIVE_BODY_MAX = 1000  # WhatsApp: 1024 for a message with buttons or a list


def _menu_fits(parts: list[str], interactive: bool) -> list[str]:
    """Buttons / a list ride on the last message, whose text WhatsApp caps at 1024 characters: if it is
    longer, its last paragraph (the "tap below" line) becomes its own message carrying the menu."""
    if not interactive or not parts or len(parts[-1]) <= INTERACTIVE_BODY_MAX:
        return parts
    body, _, last = parts[-1].rpartition("\n\n")
    if body and len(last) <= INTERACTIVE_BODY_MAX:
        return parts[:-1] + [body, last]
    return parts[:-1] + [parts[-1][:INTERACTIVE_BODY_MAX - 1] + "…"]


def _old_reports_list(lang: str, reports: list[dict]) -> str:
    head = _t(lang, "Your reports with us:", "हमारे पास आपकी रिपोर्ट:", "Hamare paas aapki reports:")
    tail = _t(lang, "Ask e.g. 'compare with my last report'.", "उदाहरण: 'मेरी पिछली रिपोर्ट से तुलना करें'।",
              "Jaise poochiye: 'meri pichli report se compare karo'.")
    return "\n".join([head] + [f"• {R.nice_date(r['report_date']) or '-'}" for r in reports] + [tail])


def _from_out(out: R.Out, lang: str, intent: str, **kw) -> Answer:
    return Answer(out.text, language=lang, events=[f"intent:{intent}"], buttons=out.buttons,
                  list_button=out.list_button, sections=out.sections, intent=intent, **kw)


def pause_bot(phone: str) -> None:
    """Only when a staff member actually takes over the chat (replies from the dashboard)."""
    until = db.utcnow() + timedelta(hours=settings.handoff_pause_hours)
    db.col("patients").update_one({"_id": phone}, {"$set": {"bot_paused_until": until}}, upsert=True)


def resume_bot(phone: str) -> None:
    db.col("patients").update_one({"_id": phone}, {"$unset": {"bot_paused_until": ""}})


def bot_paused(phone: str) -> bool:
    p = db.col("patients").find_one({"_id": phone}, {"bot_paused_until": 1}) or {}
    until = p.get("bot_paused_until")
    return bool(until and until > db.utcnow())


async def answer_message(phone: str, text: str, *, inbound_id: int | None = None,
                         interactive_id: str = "") -> Answer:
    """One reply, with the AI tokens it used (0 for questions answered from the report data)."""
    tokens = start_turn()
    ans = await _answer(phone, text, inbound_id=inbound_id, interactive_id=interactive_id)
    ans.tokens = tokens
    return ans


async def _answer(phone: str, text: str, *, inbound_id: int | None = None, interactive_id: str = "") -> Answer:
    """One reply for one inbound turn: safety first, report state, then understand -> handlers -> compose."""
    text = (text or "").strip()[:2000]
    everyone, recent = await asyncio.gather(asyncio.to_thread(load_reports, phone, 20),
                                            asyncio.to_thread(memory.user_texts, phone, settings.history_turns))
    earlier = recent[1:] if recent and recent[0].strip() == text else recent
    lang = G.resolve_language(text, earlier)  # from the LATEST message; "ok"/"👍" keep the current language
    if interactive_id.startswith("person:"):  # picked whose report (family number)
        return await _picked_person(phone, interactive_id.partition(":")[2], everyone, lang, inbound_id)
    mine, must_pick = await asyncio.to_thread(family.scope, phone, everyone)
    reports = mine[:3]
    early = await _before_report(phone, text, interactive_id, lang, reports, must_pick=must_pick)
    if early is not None:
        return early
    from app.rag import answer as rag
    scope, reports = await asyncio.to_thread(rag.attach, phone, reports)
    ctx = await _context(phone, text, interactive_id, lang, inbound_id, reports, recent)
    if scope:
        ctx.extra["scope"] = scope
        from app.understanding.understanding_service import SAFETY_INTENTS, detect, get_service
        if not {h.name for h in detect(text, get_service().specs)} & SAFETY_INTENTS:
            routed = await rag.route(ctx)
            if isinstance(routed, TurnContext):
                ctx = routed  # the same question, about another report
            elif routed is not None:
                from app.domain.models import Question, Understanding
                und = Understanding(lang, ctx.script_name, [Question(routed.intent, routed.used_tests, raw=text)])
                await asyncio.to_thread(_save_focus, phone, und, [routed], ctx)
                return _to_answer(phone, ctx, routed)
    from app.handlers.registry import get
    from app.understanding.understanding_service import get_service
    und = await get_service().understand(ctx)
    replies = await asyncio.gather(*(get(q.intent).handle(ctx, q) for q in und.questions))
    await asyncio.to_thread(_save_focus, phone, und, list(replies), ctx)
    return _to_answer(phone, ctx, await _no_repeat(ctx, und, merge(list(replies))))


# replies with a fixed text: the same one again for a different question means the question was not answered.
# (A value or a count asked twice in other words is rightly the same answer, so those are not here.)
REPEAT_CHECK = {"report_overview", "diet_lifestyle", "clarify", "out_of_range_list", "list_tests", "lab_services",
                "why_abnormal", "which_doctor", "off_topic"}


async def _no_repeat(ctx, und, out):  # noqa: ANN001
    """The patient typed something new but would get a reply they already have: let the AI answer the new words."""
    if ctx.interactive_id or out.intent not in REPEAT_CHECK:
        return out
    earlier = await asyncio.to_thread(memory.question_already_answered_with, ctx.phone, out.text)
    from app.understanding.coverage import same_question
    if earlier is None or same_question(earlier, ctx.text):
        return out
    from app.handlers import _llm
    focus = [t for t in (ctx.test(n) for n in und.questions[-1].tests) if t]
    gen = await _llm.generate(ctx, ctx.text, focus=focus, intent="open_question",
                              task=f"The patient already got the reply below for another message. Do not repeat it; answer "
                                   f"what this message asks.\nEARLIER REPLY: {out.text[:300]}")
    if gen is None or not gen.text:
        return out
    gen.events.append(f"repeat_avoided:{out.intent}")
    return gen


async def _picked_person(phone: str, rid: str, everyone: list[dict], lang: str, inbound_id: int | None) -> Answer:
    rep = next((r for r in everyone if r["report_id"] == rid), None)  # only this phone's own reports
    if rep is None:
        return _finalize(phone, Answer(msg_no_report(lang), language=lang, events=["pick_unknown_report"]))
    question = await asyncio.to_thread(family.pending_question, phone)
    await asyncio.to_thread(family.set_active, phone, rid)
    audit.log("family_report_selected", phone=phone, report_id=rid)
    if question:
        return await _answer(phone, question, inbound_id=inbound_id)
    name = (rep.get("patient_name") or "").split()[0].title() if rep.get("patient_name") else ""
    return _finalize(phone, Answer(_t(lang, f"Okay, we're now talking about {name}'s report. What would you like to know?",
                                      f"ठीक है, अब हम {name} की रिपोर्ट की बात कर रहे हैं। आप क्या जानना चाहते हैं?",
                                      f"Theek hai, ab hum {name} ki report ki baat kar rahe hain. Aap kya jaanna chahte hain?"),
                                   language=lang, events=["family_switched"], intent="family_pick"))


async def _privacy(phone: str, text: str, iid: str, lang: str, reports: list[dict],
                   must_pick: bool) -> Answer | None:
    """DPDP requests, family numbers and the optional identity check (after safety, before any report data)."""
    if iid in ("erase:yes", "erase:no"):
        if iid == "erase:no":
            return _finalize(phone, Answer(erase.kept_reply(lang), language=lang, events=["erase_cancelled"]))
        await asyncio.to_thread(erase.erase, phone)
        return Answer(erase.erased_reply(lang), language=lang, events=["data_erased"], intent="erase",
                      parts=[erase.erased_reply(lang)])
    if erase.ERASE_RE.search(text):
        body, buttons = erase.confirm_prompt(lang)
        return _finalize(phone, Answer(body, language=lang, buttons=buttons, events=["erase_requested"],
                                       intent="erase"))
    if erase.ACCESS_RE.search(text):
        return _finalize(phone, Answer(await asyncio.to_thread(erase.access_summary, phone, lang), language=lang,
                                       events=["access_log"], intent="access_log"))
    if not reports:
        return None
    if must_pick or family.SWITCH_RE.match(text):
        await asyncio.to_thread(family.remember_question, phone, "" if family.SWITCH_RE.match(text) else text, iid)
        body, button, sections = family.pick_list(await asyncio.to_thread(load_reports, phone, 20), lang)
        return _finalize(phone, Answer(body, language=lang, list_button=button, sections=sections,
                                       events=["family_pick"], intent="family_pick"))
    rep = reports[0]
    if verify.locked(phone):
        return _finalize(phone, Answer(verify.locked_reply(lang), language=lang, events=["verify_locked"]))
    if verify.waiting(phone) and verify.needed(phone, rep):
        ok, reply, question = await verify.check(phone, rep, text, lang)
        if not ok:
            return _finalize(phone, Answer(reply, language=lang, events=["verify_failed"], intent="verify"))
        if question:
            return await _answer(phone, question)
        return _finalize(phone, Answer(_t(lang, "Thank you, verified ✅ What would you like to know about the report?",
                                          "धन्यवाद, पुष्टि हो गई ✅ रिपोर्ट के बारे में आप क्या जानना चाहते हैं?",
                                          "Thank you, verify ho gaya ✅ Report ke baare mein kya jaanna chahte hain?"),
                                       language=lang, events=["verified"], intent="verify"))
    if verify.needed(phone, rep):
        return _finalize(phone, Answer(await asyncio.to_thread(verify.ask, phone, rep, text, lang), language=lang,
                                       events=["verify_asked"], intent="verify"))
    return None


async def _before_report(phone: str, text: str, iid: str, lang: str, reports: list[dict],
                         must_pick: bool = False) -> Answer | None:
    """Answers that never depend on the report or the AI: help, emergency, no report, report state."""
    cmd = text.lower().strip(" .!?")
    if cmd in ("help", "menu"):
        return _finalize(phone, Answer(msg_help(), language="en", events=["cmd:help"]))
    if G.is_emergency(text):
        await alerts.alert("emergency", phone, reason="emergency words in a message")
        audit.log("emergency_detected", phone=phone, details={"source": "pattern"})
        return _finalize(phone, Answer(msg_emergency(lang), language=lang, events=["emergency"], intent="emergency"))
    if iid == "talk_lab" or G.wants_human(text):
        already = handoff_open(phone)
        await alerts.alert("human", phone, reason="patient asked for the lab team")
        return _finalize(phone, Answer(msg_handoff(lang, already), handoff=True, language=lang,
                                       events=["handoff_request"], intent="talk_to_human"))
    gate = await _privacy(phone, text, iid, lang, reports, must_pick)
    if gate is not None:
        return gate
    if _asks_for_doctor(text, iid):  # verified details from the database, whatever the report's state
        from app.contacts.doctor_contact import direct_answer, get_patient_doctor_contact
        rid = reports[0]["report_id"] if reports else None
        c = await asyncio.to_thread(get_patient_doctor_contact, phone, rid)
        return _finalize(phone, Answer(direct_answer(c, lang), language=lang, intent="doctor_contact",
                                       events=[f"doctor_contact:{c.source}"]))
    if not reports:
        return _finalize(phone, Answer(msg_no_report(lang), language=lang, events=["no_report"]))
    from app import flow  # late import (flow -> conversation -> answer)
    latest = reports[0]
    state = flow.report_state(latest)
    if state == "processing":
        first = await asyncio.to_thread(flow.remember_waiting_question, phone, latest["report_id"], text, iid)
        if not first:
            return Answer("", language=lang, events=["report_processing:queued"], silent=True)
        return _finalize(phone, _from_out(R.wait_message(lang), lang, "report_processing"))
    if state == "needs_review":
        return _finalize(phone, _from_out(R.needs_review_message(latest, lang), lang, "needs_review"))
    if cmd in ("old reports", "old report", "previous reports", "my reports"):
        return _finalize(phone, Answer(_old_reports_list(lang, reports), language=lang, events=["cmd:old_reports"]))
    return None


def _asks_for_doctor(text: str, iid: str) -> bool:
    from app.understanding.understanding_service import quick_intent
    return iid == "doctor_contact" or quick_intent(text, iid) == "doctor_contact"


async def _context(phone: str, text: str, iid: str, lang: str, inbound_id: int | None, reports: list[dict],
                   recent: list[str]) -> TurnContext:
    from app.reports.report_repository import MongoReportRepository
    latest, older = reports[0], reports[1:]
    tests, focus = await asyncio.gather(asyncio.to_thread(MongoReportRepository().assessed, latest, older),
                                        asyncio.to_thread(_load_focus, phone))
    script = other_script(text)
    ctx = TurnContext(phone, text, iid, lang, script, inbound_id, latest, older, tests, recent, focus)
    ctx.extra["index"] = await asyncio.to_thread(MongoReportRepository().index, tests)
    return ctx


def _load_focus(phone: str) -> dict:
    p = db.col("patients").find_one({"_id": phone}, {"focus": 1}) or {}
    return p.get("focus") or {}


def _save_focus(phone: str, und, replies: list, ctx: TurnContext) -> None:  # noqa: ANN001
    used = [t for r in replies for t in r.used_tests if ctx.test(t)]
    q = und.questions[-1]
    focus = {"tests": list(dict.fromkeys(used or q.tests))[:4] or ctx.focus.get("tests", []),
             "intent": q.intent if q.intent not in ("clarify", "greeting_thanks", "off_topic") else
             ctx.focus.get("intent", ""), "group": q.group, "pending_intent": ctx.extra.get("pending_intent", "")}
    db.col("patients").update_one({"_id": phone}, {"$set": {"focus": focus}})


LONG_ANSWER_CHARS = 300
ALWAYS_BUTTONS = {"report_overview", "clarify", "erase_request"}   # the summary, and "what did you mean?" questions
SAME_AS = {"report_overview": "summary", "out_of_range_list": "out_of_range", "list_tests": "all_tests",
           "diet_lifestyle": "diet", "why_abnormal": "why", "get_report": "get_report"}


def useful_buttons(r, tapped: str = "") -> list:  # noqa: ANN001
    """Buttons only under the summary, a clarifying question or a long answer; never one that repeats what
    was just answered."""
    intents = set(r.intent.split("+"))
    if not intents & ALWAYS_BUTTONS and len(r.text) < LONG_ANSWER_CHARS:
        return []
    done = {SAME_AS[i] for i in intents if i in SAME_AS}
    return [b for b in r.buttons if b[0] != tapped and b[0].partition(":")[0] not in done][:3]


NO_DATE = {"greeting_thanks", "off_topic", "talk_to_human", "erase_request", "lab_services", "doctor_contact", "clarify", "emergency",
           "medicine_question", "diagnosis_question", "report_info", "get_report"}


def _dated(ctx: TurnContext, r) -> str:  # noqa: ANN001
    """With several reports in play, every answer about results names its report."""
    if not ctx.extra.get("scope") or set(r.intent.split("+")) & NO_DATE or not r.text.strip() or (r.from_llm and r.source == "none"):
        return r.text
    day = r.report_date or R.full_date(ctx.report.get("report_date"))
    if not day or day in r.text:
        return r.text
    return r.text + "\n\n" + _t(ctx.lang, f"📅 {day} report", f"📅 {day} की रिपोर्ट", f"📅 {day} ki report")


def _to_answer(phone: str, ctx: TurnContext, r) -> Answer:  # noqa: ANN001
    lang = "other" if ctx.script_name else ctx.lang
    r.text = _dated(ctx, r)
    ans = Answer(r.text, r.handoff, lang, r.used_tests, r.events, escalation=r.escalation,
                 escalation_reason=r.escalation_reason, buttons=useful_buttons(r, ctx.interactive_id), list_button=r.list_button,
                 sections=r.sections, send_pdf=r.send_pdf, silent=r.silent, intent=r.intent,
                 rag=dict(ctx.extra["scope"].log) if ctx.extra.get("scope") else {})
    if r.send_pdf and not r.text:
        return ans
    if not r.text.strip():
        out = R.fallback(ctx.lang)
        ans.reply, ans.buttons = out.text, out.buttons
        ans.events.append("empty_reply_fallback")
    if ctx.extra.get("critical_discussed"):
        ans.events.append("critical_discussed")
    report_talk = r.from_llm or bool(r.used_tests) or r.intent in POPULATION_INTENTS
    return _finalize(phone, ans, report_id=ctx.report["report_id"] if r.from_llm else None,
                     report=ctx.report if report_talk else None, question=ctx.text)


POPULATION_INTENTS = {"report_overview", "out_of_range_list", "is_normal", "get_value", "reference_range",
                      "severity", "group_summary", "test_info", "explain_test", "category", "open_question"}
