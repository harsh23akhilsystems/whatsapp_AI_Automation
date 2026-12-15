"""Report lifecycle and proactive sends.

State per report:  processing  ->  ready  |  needs_review
  - Nothing is sent to the patient while a report is `processing`.
  - When it becomes ready (or needs review), `deliver_on_ready` sends - inside the 24h window - the PDF
    (exactly once per report and phone) and then the summary message (exactly once), and answers a
    question the patient asked while they were waiting. Outside the window it sends the report-ready
    template once and parks the PDF; `flush_for` sends PDF + summary when the patient replies.
  - needs_review: the patient gets the PDF and a polite "our team is reviewing" note; staff are alerted.
  - Critical values: staff are alerted for a call-back.
"""
from __future__ import annotations

import logging

from app import alerts, db
from app.ai import guardrails as G
from app.ai import memory
from app.ai import replies as R
from app.config import settings
from app.delivery import report_filename, window_open
from app.reports import catalog as C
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


async def _send_bundle(phone: str, rep: dict, lang: str) -> list[str]:
    """PDF (once) + the ready/needs-review message (once)."""
    client = get_client()
    done: list[str] = []
    if db.col("reports").count_documents({"report_id": rep["report_id"], "pdf_size": {"$gt": 0}}):
        r = await client.send_document(phone, rep["report_id"], report_filename(rep.get("report_date")),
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
    elif any(t["severity"] == "critical" for t in enriched(rep)):
        await alerts.alert("critical_value", phone, report_id=report_id, reason="critical value(s)")

    lang = patient_lang(phone)
    if window_open(phone):
        done = await _send_bundle(phone, rep, lang)
        await _answer_waiting_question(phone, rep)
        return ",".join(done) or "already_sent"

    client = get_client()
    if not _claim(report_id, "template_sent"):
        return "template:already_sent"
    t = await client.send_template(phone, rep.get("patient_name"), report_id=report_id,
                                   tests=_tests_label(rep), sample_date=R.nice_date(rep.get("report_date")),
                                   hindi=lang == "hi")
    if t.status in ("failed", "blocked"):
        db.col("reports").update_one({"report_id": report_id}, {"$set": {"template_sent": False}})
        return f"template:{t.status}"
    client.queue_pending_document(phone, report_id, report_filename(rep.get("report_date")),
                                  PDF_CAPTION.get(lang, PDF_CAPTION["en"]).format(lab=settings.lab_name))
    return f"template:{t.status},document:pending"


def _tests_label(rep: dict) -> str:
    cats = list(C.by_category(C.enrich(rep)))
    return ", ".join(cats[:3]) if cats else "your tests"


async def flush_for(phone: str) -> bool:
    """Patient wrote (window open): send any parked PDF + its summary. True if something was sent."""
    sent = False
    for row in list(db.col("outbox").find({"phone": phone, "status": "pending", "kind": "document"}).sort("_id", 1)):
        if not db.col("outbox").update_one({"_id": row["_id"], "status": "pending"},
                                           {"$set": {"status": "superseded"}}).modified_count:
            continue
        rep = load(row.get("pdf_report_id") or "")
        if rep and report_state(rep) != "processing":
            await _send_bundle(phone, rep, patient_lang(phone))
            sent = True
    return sent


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
