"""Report lifecycle and proactive sends.

State per report:  processing  ->  ready  |  needs_review
  - Nothing is sent to the patient while a report is `processing`.
  - When it becomes ready (or needs review), `deliver_on_ready` sends the approved template with the PDF
    attached (app/delivery.py) at once - no waiting for the patient. If the patient is chatting right now
    (24h window open) the summary card follows straight away and a question asked while waiting is answered.
  - Otherwise the summary card (exactly once) goes when the patient first writes or taps "Explain my report"
    (`flush_for`).
  - needs_review: the patient gets the PDF and a polite "our team is reviewing" note; staff are alerted.
  - Critical values: staff are alerted for a call-back.
"""
from __future__ import annotations

import logging

from app import alerts, audit, db
from app import delivery as D
from app.ai import guardrails as G
from app.ai import memory
from app.ai import replies as R
from app.config import settings
from app.delivery import report_filename, window_open
from app.privacy import family
from app.reports import catalog as C
from app.safety import critical
from app.utils import mask_phone
from app.whatsapp.client import get_client

log = logging.getLogger("labbot.flow")

PDF_CAPTION = {"en": "📄 Your {lab} report", "hi": "📄 आपकी {lab} रिपोर्ट", "hinglish": "📄 Aapki {lab} report"}


def report_state(rep: dict) -> str:
    """ready | needs_review | processing, from the stored extraction result."""
    ex = rep.get("extraction") or {}
    st = ex.get("status")
    if st in ("pending", "processing"):
        return "processing"
    tests = (rep.get("structured") or {}).get("tests", [])
    if not tests or st == "failed":
        return "needs_review"
    uncertain = sum(1 for t in tests if t.get("uncertain"))
    total, done = ex.get("total_pages") or 0, ex.get("processed_pages") or 0
    if uncertain > 0.3 * len(tests) or (total and done < 0.5 * total):
        return "needs_review"
    return "ready"


def patient_lang(phone: str) -> str:
    """Language for proactive messages: the patient's latest message that carried a language signal."""
    return G.resolve_language("", memory.user_texts(phone, 5))


def load(report_id: str) -> dict | None:
    return db.col("reports").find_one({"report_id": report_id}, db.NO_PDF)


def older_reports(rep: dict) -> list[dict]:
    return list(db.col("reports").find({"phone": rep["phone"], "report_id": {"$ne": rep["report_id"]},
                                        "created_at": {"$lt": rep["created_at"]}}, db.NO_PDF)
                .sort([("report_date", -1), ("created_at", -1)]).limit(2))


def enriched(rep: dict) -> list[dict]:
    return C.enrich(rep, older_reports(rep))


def _claim(report_id: str, flag: str) -> bool:
    """Atomically set a once-only flag; True only for the first caller."""
    return db.col("reports").update_one({"report_id": report_id, flag: {"$ne": True}},
                                        {"$set": {flag: True}}).modified_count == 1


async def send_out(phone: str, out: R.Out, *, report_id: str | None = None):
    """One message: list / buttons / text. Interactive only inside the 24h window; text otherwise."""
    client = get_client()
    if (out.sections or out.buttons) and window_open(phone):
        if out.sections:
            return await client.send_list(phone, out.text, out.list_button, out.sections, report_id=report_id)
        return await client.send_buttons(phone, out.text, out.buttons, report_id=report_id)
    return await client.send_text(phone, out.text, report_id=report_id)


async def _send_summary(phone: str, rep: dict, lang: str) -> list[str]:
    """The ready / needs-review card, exactly once per report (plus the PDF in chat if the template
    could not carry it: fallback path only)."""
    done: list[str] = []
    if rep.get("pdf_via_chat") and D.has_stored_pdf(rep["report_id"]) and D.pdf_too_large(rep["report_id"]):
        link = D.link_text(rep["report_id"], lang)
        if link:
            r = await get_client().send_text(phone, link, report_id=rep["report_id"])
            audit.log("report_link_sent", phone=phone, report_id=rep["report_id"])
            done.append(f"link:{r.status}")
    elif rep.get("pdf_via_chat") and D.has_stored_pdf(rep["report_id"]):
        r = await get_client().send_document(phone, rep["report_id"],
                                             report_filename(rep.get("report_date"), rep.get("patient_name")),
                                             PDF_CAPTION.get(lang, PDF_CAPTION["en"]).format(lab=settings.lab_name))
        done.append(f"document:{r.status}")
    if _claim(rep["report_id"], "ready_notified"):
        state = report_state(rep)
        out = R.needs_review_message(rep, lang) if state == "needs_review" else R.ready_message(rep, enriched(rep), lang)
        res = await send_out(phone, out, report_id=rep["report_id"])
        memory.save_message(phone, "out", out.text, meta={"kind": "report_ready", "report_id": rep["report_id"],
                                                          "disclaimer_report": rep["report_id"],
                                                          "outbox_id": res.outbox_id})
        done.append(f"{'review' if state == 'needs_review' else 'summary'}:{res.status}")
    return done


async def deliver_on_ready(report_id: str) -> str:
    """Called once extraction has finished (inline or background). Returns a delivery summary."""
    rep = load(report_id)
    if not rep:
        return "missing"
    state = report_state(rep)
    if state == "processing":
        return "processing"
    db.col("reports").update_one({"report_id": report_id}, {"$set": {"state": state}})
    rep["state"] = state
    phone = rep["phone"]
    if state == "needs_review":
        await alerts.alert("needs_review", phone, report_id=report_id, reason="extraction incomplete")
    else:
        await critical.on_critical(phone, report_id, enriched(rep), "report_ready")
    lang = patient_lang(phone)
    done = [await D.send_report(rep, lang)]
    if not done[0].startswith("consent"):
        family.set_active(phone, report_id)  # a family number now talks about the newest report
    if window_open(phone) and done[0].startswith("template:") and "already" not in done[0]:
        done += await _send_summary(phone, load(report_id) or rep, lang)  # the patient is chatting now
        await _answer_waiting_question(phone, rep)
    return ",".join(done)


async def flush_for(phone: str) -> bool:
    """The patient wrote (window open): send the summary card of a delivered report they haven't seen yet.
    True if something was sent."""
    rows = db.col("reports").find({"phone": phone, "template_sent": True, "ready_notified": {"$ne": True}},
                                  {"report_id": 1}).sort([("report_date", -1), ("created_at", -1)]).limit(1)
    for row in list(rows):
        rep = load(row["report_id"])
        if rep and report_state(rep) != "processing":
            return bool(await _send_summary(phone, rep, patient_lang(phone)))
    return False


# ---------------------------------------------------- waiting questions ---

def remember_waiting_question(phone: str, report_id: str, text: str, interactive_id: str = "") -> bool:
    """Store the latest question asked while the report is processing. True if this is the first one
    (so the "one moment" reply is sent only once)."""
    from app.understanding.understanding_service import quick_intent
    small_talk = quick_intent(text, interactive_id) == "greeting_thanks"
    q: dict = {"report_id": report_id}
    if small_talk:  # "hello??" must not replace a real question asked earlier
        q["waiting_question"] = None
    res = db.col("reports").find_one_and_update(q, {"$set": {"waiting_question": {"text": text, "iid": interactive_id}}})
    if res is None:  # kept the earlier question
        return False
    return not res.get("waiting_question")


async def _answer_waiting_question(phone: str, rep: dict) -> None:
    doc = db.col("reports").find_one_and_update({"report_id": rep["report_id"], "waiting_question": {"$ne": None}},
                                                {"$set": {"waiting_question": None}})
    q = (doc or {}).get("waiting_question")
    if not q or not q.get("text"):
        return
    from app.understanding.understanding_service import quick_intent
    if quick_intent(q["text"], q.get("iid", "")) == "greeting_thanks":
        return  # the summary just sent is the answer
    from app.conversation import _phone_lock, respond  # late import: conversation imports this module
    log.info("answering the question %s asked while the report was processing", mask_phone(phone))
    async with _phone_lock(phone):
        await respond(phone, q["text"], interactive_id=q.get("iid", ""), after_ready=True)
