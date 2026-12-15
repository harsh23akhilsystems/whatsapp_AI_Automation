"""Answering engine: one reply (one or more WhatsApp messages) for one inbound message.

  emergency / talk-to-lab (code, never depends on the LLM)
  -> THIS phone's reports -> report still processing? (wait note once; the question is answered when ready)
  -> needs review? (polite note) -> intent router:
       summary / out-of-range / list / category / lab services -> built in code from the structured
                                                                   report (free, instant, exact numbers)
       explain a named test -> value cards by code + short explanation by the LLM
       anything else        -> LLM over the structured values only (never raw PDF text)
  -> guardrails (medicine, invented numbers, language; regenerate once) -> post-processing
     (no page/internal words, WhatsApp format, split <= 700 chars) -> verified contacts by code.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from datetime import timedelta


from app import alerts
from app.ai import escalation as E
from app.ai import guardrails as G
from app.ai import memory
from app.ai import postprocess as P
from app.ai import replies as R
from app.ai import router as RT
from app.ai import schemas
from app.reports import catalog as C
from app.ai.llm import LLMError, get_llm
from app.config import BASE_DIR, settings
from app import db
from app.utils import mask_phone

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


MEDIA_REPLY = "I can only read text messages right now, please type your question."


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
                 parse_status=r.get("parse_status"), extraction=r.get("extraction") or {}) for r in rows]


def _report_json(rep: dict, tests: list[dict] | None = None) -> str:
    """The values the LLM sees: computed status/severity and previous value; no pages, no raw text."""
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
        nums |= G.numbers_in(r.get("report_date") or "")
    for t in user_texts:  # the patient may quote a (wrong) number; repeating it to correct it is fine
        nums |= G.numbers_in(t)
    return nums


def grounded_fallback(question: str, tests: list[dict], lang: str = "en") -> str:
    """Deterministic reply straight from the assessed values (when the LLM can't give a safe answer)."""
    chosen = C.resolve_tests(question, tests) or [t for t in tests if t["severity"] != "normal"
                                                   and t["status"] != "unknown"] or tests[:5]
    if not chosen:
        return ""
    head = _t(lang, "Here is what your report shows:", "आपकी रिपोर्ट में यह है:", "Aapki report mein yeh hai:")
    return "\n".join([head] + [R.test_line(t, lang) for t in chosen[:6]])


# ---------------------------------------------------------------- prompts ---

def _partial_note(rep: dict) -> str:
    ex = rep.get("extraction") or {}
    if ex.get("status") == "completed" or not ex.get("total_pages"):
        return ""
    return ("\nNOTE: a few results of this report may not be listed above yet. If the patient asks about a test "
            "that is not listed, say you don't see it in the results you have and that the lab team can check it "
            "for them. Do not say the test was not done.")


def load_system_prompt(rep: dict, older: list[dict], tests: list[dict], version: str | None = None) -> str:
    version = version or settings.prompt_version
    tpl = (BASE_DIR / "prompts" / f"assistant_{version}.txt").read_text(encoding="utf-8")
    older_txt = ""
    if older:
        parts = [f"- {o.get('report_date') or 'earlier'}: {_report_json(o, C.enrich(o))}" for o in older]
        older_txt = "OLDER REPORTS OF THIS PATIENT (only for comparison questions):\n" + "\n".join(parts)
    values = {
        "LAB_NAME": settings.lab_name, "MAX_REPLY_CHARS": str(settings.max_reply_chars),
        "patient_name": R.first_name(rep.get("patient_name")) or "the patient",
        "report_date": rep.get("report_date") or "unknown",
        "report_json": _report_json(rep, tests) + _partial_note(rep), "older_reports": older_txt,
        "report_text": "",  # older prompt versions: the LLM no longer gets raw report text
    }
    # single-pass substitution so braces inside the report can't be interpreted as placeholders
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), tpl)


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


def _finalize(phone: str, ans: Answer, *, report_id: str | None = None) -> Answer:
    """Add verified contacts (by code) and, for AI replies, the one-per-report disclaimer; split."""
    parts = P.split_messages(ans.reply) if ans.reply else []
    tail = []
    contact = E.contact_block(ans.escalation, ans.language, phone)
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
    ans.parts = parts
    ans.reply = "\n\n".join(parts)
    return ans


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
    """Produce the reply for one inbound message. `inbound_id` excludes the current message from history."""
    text = (text or "").strip()[:2000]
    recent = memory.user_texts(phone, settings.history_turns)  # newest first, may include this message
    earlier = recent[1:] if recent and recent[0].strip() == text else recent
    lang = G.resolve_language(text, earlier)  # from the LATEST message; "ok"/"👍" keep the current language
    cmd = text.lower().strip(" .!?")

    if cmd in ("help", "menu"):
        return _finalize(phone, Answer(msg_help(), language="en", events=["cmd:help"]))

    # ---- deterministic safety + human paths (never depend on the LLM)
    first = RT.route(text, interactive_id)
    if first.intent == "emergency":
        await alerts.alert("emergency", phone, reason="emergency words in a message")
        return _finalize(phone, Answer(msg_emergency(lang), language=lang, events=["emergency"], intent="emergency"))
    if first.intent == "talk_to_human":
        already = handoff_open(phone)
        await alerts.alert("human", phone, reason="patient asked for the lab team")
        return _finalize(phone, Answer(msg_handoff(lang, already), handoff=True, language=lang,
                                       events=["handoff_request"], intent="talk_to_human"))

    reports = load_reports(phone)
    if not reports:
        return _finalize(phone, Answer(msg_no_report(lang), language=lang, events=["no_report"]))
    latest, older = reports[0], reports[1:]

    from app import flow  # late import (flow -> conversation -> answer)
    state = flow.report_state(latest)
    if state == "processing":
        first_wait = flow.remember_waiting_question(phone, latest["report_id"], text, interactive_id)
        if not first_wait:
            return Answer("", language=lang, events=["report_processing:queued"], silent=True)
        return _finalize(phone, _from_out(R.wait_message(lang), lang, "report_processing"))
    if state == "needs_review":
        return _finalize(phone, _from_out(R.needs_review_message(latest, lang), lang, "needs_review"))

    tests = C.enrich(latest, older)
    if cmd in ("old reports", "old report", "previous reports", "my reports"):
        return _finalize(phone, Answer(_old_reports_list(lang, reports), language=lang, events=["cmd:old_reports"]))
    route = RT.route(text, interactive_id, tests)
    if cmd == "summary":
        route = RT.Route("summary")
    if route.intent == "get_report":
        from app.whatsapp.client import pdf_already_sent
        if pdf_already_sent(phone, latest["report_id"]):
            msg = _t(lang, "Your report is already in this chat above 👆", "आपकी रिपोर्ट इसी चैट में ऊपर है 👆",
                     "Aapki report isi chat mein upar hai 👆")
            return _finalize(phone, Answer(msg, language=lang, events=["intent:get_report"], intent="get_report",
                                           buttons=[R.btn(lang, "summary"), R.btn(lang, "talk_lab")]))
        return Answer("", language=lang, events=["intent:get_report"], send_pdf=latest["report_id"],
                      intent="get_report")
    builders = {"summary": lambda: R.overview(latest, tests, lang),
                "out_of_range": lambda: R.out_of_range(tests, lang),
                "list_tests": lambda: R.all_tests_list(tests, lang),
                "category": lambda: R.category_tests(route.arg, tests, lang),
                "lab_services": lambda: R.lab_services(lang),
                "greeting": lambda: R.greeting(latest, lang), "thanks": lambda: R.thanks(lang)}
    if route.intent in builders:
        return _finalize(phone, _from_out(builders[route.intent](), lang, route.intent))

    # ---- LLM: explain a named test, or a free question, over the structured values only
    focus: list[dict] = []
    if route.intent == "explain_test":
        focus = ([t for t in tests if t["test"] == route.arg] if route.arg else []) or C.resolve_tests(text, tests)
        focus = focus[:3]
    question = text if not route.arg else f"Explain my {route.arg} result."
    reply_lang = LANG_NAMES[lang]
    script = other_script(text)
    if script:
        reply_lang, lang_tag = f"{script} (same script as the patient)", "other"
    else:
        lang_tag = lang

    system = load_system_prompt(latest, older, tests)
    hist = memory.history(phone, settings.history_turns, before_id=inbound_id)
    user_turn = _wrap_user(question)
    if focus:
        user_turn += ("\nTEST CARDS ARE SHOWN ABOVE YOUR REPLY for: " + ", ".join(t["test"] for t in focus)
                      + ". Do not repeat their numbers.")
    user_turn += f"\nREPLY LANGUAGE: {reply_lang}"
    messages = [{"role": "system", "content": system}, *hist, {"role": "user", "content": user_turn}]
    allowed = allowed_numbers(reports, recent + [text]) | G.numbers_in(_report_json(latest, tests))
    report_text_all = "\n".join(r["raw_text"] for r in reports)
    cards = "\n\n".join(R.test_card(t, lang) for t in focus)
    critical = [t for t in (focus or tests) if t["severity"] == "critical"]

    events: list[str] = [f"intent:{route.intent}"]
    for attempt in range(2):  # first answer + at most one regeneration
        try:
            data = await get_llm().chat_json(messages, purpose="answer", phone=phone, schema=schemas.ANSWER,
                                            cache=True, max_tokens=settings.answer_max_tokens,
                                            timeout=settings.answer_timeout_s)
        except LLMError as e:
            log.warning("LLM failed for %s: %s", mask_phone(phone), e)
            fb = grounded_fallback(question, tests, lang)
            if fb:
                return _finalize(phone, Answer(fb, language=lang, events=events + ["llm_error", "fallback_grounded"],
                                               buttons=[R.btn(lang, "summary"), R.btn(lang, "talk_lab")]))
            return _finalize(phone, Answer(msg_try_again(lang), language=lang, events=events + ["llm_error"]))

        ma = E.parse_model_answer(data)
        if not ma.reply:
            events.append("empty_reply")
            continue

        med = G.medicine_violation(ma.reply, report_text_all)
        if med is None and G.MED_TOPIC_RE.search(question + " " + ma.reply):
            if await _llm_medicine_selfcheck(ma.reply, phone):
                med = "llm self-check"
        if med:
            events.append(f"medicine_blocked:{med}")
            return _finalize(phone, Answer(msg_medicine_refusal(lang), ma.handoff, lang, ma.used_tests, events,
                                           escalation="doctor", escalation_reason="medication"))

        if not script and not G.reply_language_ok(ma.reply, lang) and attempt == 0:
            events.append(f"language_mismatch:{lang}")
            messages = messages + [
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                {"role": "user", "content": (
                    f"SYSTEM CHECK: the patient's latest message is in {reply_lang}, but your reply is not. "
                    f"Rewrite the same answer in {reply_lang} only (keep test names, numbers and units as "
                    "written). Same JSON format.")},
            ]
            continue

        bad = G.ungrounded_numbers(ma.reply, allowed)
        if bad:
            events.append(f"ungrounded_numbers:{','.join(bad)}")
            messages = messages + [
                {"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                {"role": "user", "content": (
                    f"SYSTEM CHECK: your reply contained numbers that are NOT in the report: {', '.join(bad)}. "
                    "Rewrite the reply using only values exactly as written in the report. Do not calculate "
                    "new numbers. Same JSON format.")},
            ]
            continue

        d = E.decide(question, ma, latest)
        if d.note:
            events.append(d.note)
        events.append(f"source:{ma.answer_source}")
        reply = P.clean(ma.reply, lang if not script else "other")
        if critical and not re.search(r"today|aaj|आज", reply, re.I):
            reply += "\n\n" + _t(lang, "Please speak to a doctor today about this result.",
                                 "कृपया इस रिज़ल्ट के बारे में आज ही डॉक्टर से बात करें।",
                                 "Is result ke baare mein aaj hi doctor se baat kar lijiye.")
            events.append("critical_nudge")
        if critical:
            await alerts.alert("critical_value", phone, report_id=latest["report_id"], reason="patient asked about it")
        if cards:
            reply = f"{cards}\n\n{reply}"
        buttons: list = []
        if ma.answer_source == "none" or (route.intent == "llm" and not ma.used_tests):
            buttons = [R.btn(lang, "summary"), R.btn(lang, "out_of_range"), R.btn(lang, "talk_lab")]
        elif focus:
            buttons = [R.btn(lang, "out_of_range"), R.btn(lang, "all_tests"), R.btn(lang, "talk_lab")]
        ans = Answer(reply, ma.handoff, lang if not script else lang_tag, ma.used_tests, events,
                     escalation=d.kind, escalation_reason=d.reason, buttons=buttons, intent=route.intent)
        return _finalize(phone, ans, report_id=latest["report_id"])

    events.append("fallback_grounded")
    fb = grounded_fallback(question, tests, lang)
    if not fb:
        return _finalize(phone, _from_out(R.needs_review_message(latest, lang), lang, "needs_review"))
    return _finalize(phone, Answer((cards + "\n\n" if cards else "") + fb, False, lang, [], events,
                                   buttons=[R.btn(lang, "summary"), R.btn(lang, "talk_lab")]))
