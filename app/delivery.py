"""Report delivery respecting Meta's 24-hour customer-service window.

Window open  (patient messaged us in the last 24h) -> send the PDF document now.
Window closed                                      -> send the approved template,
                                                      park the PDF as `pending`;
                                                      it is sent automatically
                                                      when the patient replies.
"""
from __future__ import annotations

import re
from datetime import timedelta

from app import db
from app.config import settings
from app.whatsapp.client import get_client


def caption() -> str:
    return (f"Your {settings.lab_name} report is ready. You can ask me any question about it here, "
            "e.g. 'Is my sugar normal?'")


def window_open(phone: str) -> bool:
    p = db.col("patients").find_one({"_id": phone}, {"last_inbound_at": 1})
    last = (p or {}).get("last_inbound_at")
    return bool(last and db.utcnow() - last < timedelta(hours=24))


def report_filename(report_date: str | None) -> str:
    d = re.sub(r"[^0-9A-Za-z\-]", "", report_date or "") or "latest"
    return f"Report_{d}.pdf"


async def deliver_report(phone: str, report_id: str, has_pdf: bool, patient_name: str | None,
                         report_date: str | None) -> str:
    client = get_client()
    fname = report_filename(report_date)
    if window_open(phone):
        if has_pdf:
            r = await client.send_document(phone, report_id, fname, caption())
            return f"document:{r.status}"
        r = await client.send_text(phone, caption(), report_id=report_id)
        return f"text:{r.status}"

    t = await client.send_template(phone, patient_name, report_id=report_id)
    if t.status in ("failed", "blocked"):
        return f"template:{t.status}"
    if has_pdf:
        client.queue_pending_document(phone, report_id, fname, caption())
        return f"template:{t.status},document:pending"
    return f"template:{t.status}"
