"""Critical ("panic") value protocol.

Limits: config/critical_values.yaml (set and signed off by the pathologist). When a report has a value beyond
a limit:
  1. staff alert `critical_value` (admin page + ALERT_WEBHOOK_URL), once per report
  2. a call-back task `callback` with a due time (CRITICAL_CALLBACK_MINUTES), once per report
  3. audit_log entries: detected, alerted, and later who closed the call-back
  4. the patient gets calm wording: contact your doctor today (never a diagnosis or a medicine)
"""
from __future__ import annotations

from datetime import timedelta

from app import alerts, audit, db
from app.config import settings


async def on_critical(phone: str, report_id: str, tests: list[dict], source: str) -> bool:
    """Returns True if this call raised the protocol (False: nothing critical, or already raised)."""
    crit = [t for t in tests if t.get("severity") == "critical"]
    if not crit:
        return False
    names = sorted({str(t.get("test") or t.get("name") or "?") for t in crit})
    hid = await alerts.alert("critical_value", phone, report_id=report_id, reason=f"critical value(s) ({source})")
    if not db.col("handoffs").find_one({"phone": phone, "type": "callback", "report_id": report_id}, {"_id": 1}):
        due = db.utcnow() + timedelta(minutes=settings.critical_callback_minutes)
        db.insert("handoffs", {"phone": phone, "type": "callback", "report_id": report_id, "resolved": False,
                               "due_at": due, "reason": f"Call the patient: critical {', '.join(names)}"[:500]})
        audit.log("critical_detected", phone=phone, report_id=report_id, details={"tests": names, "source": source})
    if hid:
        audit.log("critical_alert_sent", phone=phone, report_id=report_id, details={"handoff_id": hid})
    return hid is not None


def overdue_callbacks() -> list[dict]:
    return list(db.col("handoffs").find({"type": "callback", "resolved": False, "due_at": {"$lt": db.utcnow()}}))


async def escalate_overdue() -> int:
    """A call-back past its due time raises a second, louder alert (once)."""
    n = 0
    for cb in overdue_callbacks():
        if cb.get("escalated"):
            continue
        db.col("handoffs").update_one({"_id": cb["_id"]}, {"$set": {"escalated": True}})
        await alerts.alert("callback_overdue", cb["phone"], report_id=cb.get("report_id"),
                           reason="critical-value call-back is overdue")
        audit.log("callback_overdue", phone=cb["phone"], report_id=cb.get("report_id"))
        n += 1
    return n
