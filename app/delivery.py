"""Report delivery: the PDF goes out inside the approved template the moment the report is READY.

  report_ready_v1 (Utility template, DOCUMENT header = the PDF, quick replies "Explain my report" /
  "Talk to the lab") can be sent at any time, so nothing waits for the patient to write first.

  Order on READY:  consent? -> template with PDF (once per report)
                   -> rejected/failed: alert staff + configured fallback template (text); the PDF then
                      follows in chat as soon as the patient writes (the only case that waits)
  Later:  first message / tap from the patient opens the 24h window -> the summary card (once).
          Not delivered after UNDELIVERED_RETRY_HOURS -> one retry, then a staff alert (`check_undelivered`).
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from app import alerts, audit, consent, db
from app.config import settings
from app.utils import mask_phone
from app.whatsapp.client import SendResult, get_client

log = logging.getLogger("labbot.delivery")
OK = ("queued", "sent", "delivered", "read", "dry_run")


def caption() -> str:
    return (f"Your {settings.lab_name} report is ready. You can ask me any question about it here, "
            "e.g. 'Is my sugar normal?'")


def window_open(phone: str) -> bool:
    p = db.col("patients").find_one({"_id": phone}, {"last_inbound_at": 1})
    last = (p or {}).get("last_inbound_at")
    return bool(last and db.utcnow() - last < timedelta(hours=24))


def first_name(full: str | None) -> str:
    """First name only (privacy: the template may be seen by others). Titles dropped."""
    words = [w for w in re.split(r"\s+", (full or "").strip()) if w]
    words = [w for w in words if w.rstrip(".").lower() not in ("mr", "mrs", "ms", "miss", "dr", "master", "baby",
                                                                 "smt", "shri", "kumari")]
    return words[0].strip(".,").title()[:30] if words else "there"


def _date(report_date: str | None) -> datetime | None:
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y"):
        try:
            return datetime.strptime((report_date or "").strip()[:11], fmt)
        except ValueError:
            continue
    return None


def report_filename(report_date: str | None, patient_name: str | None = None) -> str:
    """MySmartLab_Report_<FirstName>_<DD-MMM-YYYY>.pdf"""
    lab = re.sub(r"[^0-9A-Za-z]", "", settings.lab_name) or "Lab"
    d = _date(report_date)
    name = re.sub(r"[^0-9A-Za-z]", "", first_name(patient_name)) or "Patient"
    return f"{lab}_Report_{name}_{d.strftime('%d-%b-%Y') if d else 'latest'}.pdf"


def sample_date(report_date: str | None) -> str:
    d = _date(report_date)
    return d.strftime("%d %b %Y").lstrip("0") if d else (report_date or "-")


def has_stored_pdf(report_id: str) -> bool:
    return db.col("reports").count_documents({"report_id": report_id, "$or": [{"pdf_size": {"$gt": 0}},
                                                                            {"pdf": {"$type": "binData"}}]}) > 0


def _claim(report_id: str, flag: str) -> bool:
    return db.col("reports").update_one({"report_id": report_id, flag: {"$ne": True}},
                                        {"$set": {flag: True}}).modified_count == 1


def _unclaim(report_id: str, flag: str) -> None:
    db.col("reports").update_one({"report_id": report_id}, {"$set": {flag: False}})


async def send_report(rep: dict, lang: str) -> str:
    """Template with the PDF, once per report. Returns a short status for logs/tests."""
    phone, rid = rep["phone"], rep["report_id"]
    if not consent.may_message(phone):
        audit.log("delivery_skipped_no_consent", phone=phone, report_id=rid)
        await alerts.alert("no_consent", phone, report_id=rid, reason="report ready but no WhatsApp opt-in")
        return "consent:missing"
    if not _claim(rid, "template_sent"):
        return "template:already_sent"
    has_pdf = has_stored_pdf(rid)
    client = get_client()
    if not settings.report_template_document:  # legacy template without a document header (e.g. hello_world)
        r = await client.send_fallback_template(phone, rep.get("patient_name"), rid,
                                                sample_date=sample_date(rep.get("report_date")), hindi=lang == "hi")
        _record(rid, "legacy_template", r)
        if r.status not in OK:
            _unclaim(rid, "template_sent")
            await alerts.alert("template_failed", phone, report_id=rid, reason=f"{r.error or r.status}"[:300])
            return f"template:{r.status}"
        if has_pdf:
            db.col("reports").update_one({"report_id": rid}, {"$set": {"pdf_via_chat": True}})
        return f"template:{r.status},pdf:after_reply"
    if has_pdf and pdf_too_large(rid):  # WhatsApp would refuse it: link in chat instead (fallback path)
        r = SendResult(0, "failed", client.mode, None, "pdf_too_large")
    elif has_pdf:
        r = await client.send_report_template(phone, rid, filename=report_filename(rep.get("report_date"),
                                                                                   rep.get("patient_name")),
                                              first_name=first_name(rep.get("patient_name")),
                                              sample_date=sample_date(rep.get("report_date")), lang=lang)
    else:
        r = SendResult(0, "failed", client.mode, None, "no PDF stored for this report")
    _record(rid, "report_template", r)
    if r.status in OK:
        audit.log("report_sent", phone=phone, report_id=rid, details={"status": r.status, "outbox_id": r.outbox_id})
        return f"template:{r.status}"
    return await _fallback(rep, lang, r)


async def _fallback(rep: dict, lang: str, failed: SendResult) -> str:
    phone, rid = rep["phone"], rep["report_id"]
    await alerts.alert("template_failed", phone, report_id=rid, reason=f"report template: {failed.error or failed.status}"[:300])
    if not settings.report_fallback_template:
        _unclaim(rid, "template_sent")  # nothing was delivered: a later retry may send it
        return f"template:{failed.status},fallback:not_configured"
    r = await get_client().send_fallback_template(phone, rep.get("patient_name"), rid,
                                                  sample_date=sample_date(rep.get("report_date")), hindi=lang == "hi")
    _record(rid, "fallback_template", r)
    if r.status not in OK:
        _unclaim(rid, "template_sent")
        return f"template:{failed.status},fallback:{r.status}"
    db.col("reports").update_one({"report_id": rid}, {"$set": {"pdf_via_chat": True}})
    return f"template:{failed.status},fallback:{r.status}"


def _record(report_id: str, what: str, r: SendResult) -> None:
    db.col("reports").update_one({"report_id": report_id}, {"$set": {
        f"delivery.{what}": {"outbox_id": r.outbox_id, "status": r.status, "error": r.error, "at": db.utcnow()}}})


def pdf_too_large(report_id: str) -> bool:
    r = db.col("reports").find_one({"report_id": report_id}, {"pdf_size": 1}) or {}
    return float(r.get("pdf_size") or 0) > settings.pdf_link_above_mb * 1024 * 1024


def link_text(report_id: str, lang: str) -> str:
    from app.privacy import links
    url = links.make(report_id)
    if not url:
        return ""
    h = int(settings.link_valid_hours)
    return {"hi": f"📄 आपकी रिपोर्ट यहाँ खोलें (लिंक {h} घंटे चलेगा): {url}",
            "hinglish": f"📄 Apni report yahan kholiye (link {h} ghante chalega): {url}"}.get(
        lang, f"📄 Open your report here (the link works for {h} hours): {url}")


async def on_send_failed(wa_message_id: str) -> None:
    """Meta reported a report template as failed (e.g. number not on WhatsApp): staff alert, plus an SMS with
    a signed, expiring link if an SMS provider is configured."""
    from app.providers.notify import get_sms
    row = db.col("outbox").find_one({"wa_message_id": wa_message_id, "kind": "template",
                                     "pdf_report_id": {"$ne": None}}, {"phone": 1, "pdf_report_id": 1, "error": 1})
    if not row:
        return
    phone, rid = row["phone"], row["pdf_report_id"]
    await alerts.alert("send_failed", phone, report_id=rid, reason=f"WhatsApp: {row.get('error') or 'failed'}"[:300])
    sms, text = get_sms(), link_text(rid, "en")
    if sms is not None and text and consent.status(phone) != "out":
        ok = await sms.send(phone, f"{settings.lab_name}: your report is ready. {text}")
        audit.log("report_link_sms", phone=phone, report_id=rid, details={"sent": ok, "provider": sms.name})


# ------------------------------------------------------ undelivered watch ---

async def check_undelivered(now: datetime | None = None) -> dict:
    """Report templates still not delivered after UNDELIVERED_RETRY_HOURS: retry once, then alert staff."""
    now = now or db.utcnow()
    cutoff = now - timedelta(hours=settings.undelivered_retry_hours)
    out = {"retried": 0, "flagged": 0}
    rows = db.col("outbox").find({"kind": "template", "pdf_report_id": {"$ne": None},
                                  "status": {"$in": ["sent", "failed", "queued"]}, "created_at": {"$lt": cutoff},
                                  "undelivered_handled": {"$ne": True}})
    for row in list(rows):
        db.col("outbox").update_one({"_id": row["_id"]}, {"$set": {"undelivered_handled": True}})
        rid, phone = row["pdf_report_id"], row["phone"]
        rep = db.col("reports").find_one({"report_id": rid}, {"retry_count": 1, "patient_name": 1, "report_date": 1,
                                                             "phone": 1, "report_id": 1})
        if rep and not rep.get("retry_count"):
            db.col("reports").update_one({"report_id": rid}, {"$set": {"retry_count": 1, "template_sent": False}})
            db.col("outbox").update_one({"_id": row["_id"]}, {"$set": {"status": "superseded"}})
            log.info("retrying undelivered report %s for %s", rid, mask_phone(phone))
            await send_report(rep, "en")
            out["retried"] += 1
        else:
            await alerts.alert("undelivered", phone, report_id=rid, reason="report not delivered after a retry")
            out["flagged"] += 1
    return out
