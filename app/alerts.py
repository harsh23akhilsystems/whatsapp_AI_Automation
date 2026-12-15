"""Staff alerts: critical values, reports needing review, emergencies, "talk to the lab".

Every alert is a row in the `handoffs` collection (type + resolved flag), shown on the admin page.
If ALERT_WEBHOOK_URL is set (Slack/Teams/Google Chat incoming webhook), a short message is posted too.
Alerts never contain test values, names or full phone numbers.
"""
from __future__ import annotations

import logging

import httpx

from app import db
from app.config import settings
from app.utils import mask_phone, record_error

log = logging.getLogger("labbot.alerts")

LABELS = {"human": "Patient asked to talk to the lab", "critical_value": "Critical value in a report",
          "needs_review": "Report needs manual review", "emergency": "Patient described emergency symptoms",
          "template_failed": "Report template could not be sent", "undelivered": "Report not delivered",
          "no_consent": "Report ready but no WhatsApp consent", "unanswered": "A patient message got no reply",
          "review": "Reply picked for quality review", "callback": "Call the patient back (critical value)",
          "send_failed": "WhatsApp message could not be sent", "callback_overdue": "Critical call-back is overdue"}


async def alert(kind: str, phone: str, *, report_id: str | None = None, reason: str = "") -> int | None:
    """Create (or reuse an open) alert. Returns the handoff id, or None if an open one already exists."""
    q = {"phone": phone, "type": kind, "resolved": False}
    if report_id:
        q["report_id"] = report_id
    if db.col("handoffs").find_one(q, {"_id": 1}):
        return None
    hid = db.insert("handoffs", {"phone": phone, "type": kind, "report_id": report_id, "reason": reason[:500],
                                 "resolved": False})
    log.warning("ALERT %s for %s (report %s)", kind, mask_phone(phone), report_id or "-")
    if settings.alert_webhook_url:
        text = f"[{settings.lab_name}] {LABELS.get(kind, kind)}: patient {mask_phone(phone)}" + (
            f", report {report_id}" if report_id else "") + ". Open the admin page for details."
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                await c.post(settings.alert_webhook_url, json={"text": text})
        except httpx.HTTPError as e:
            record_error("alert_webhook", f"{type(e).__name__}")
    return hid
