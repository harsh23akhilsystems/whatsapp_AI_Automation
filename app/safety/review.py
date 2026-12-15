"""Review queue for a person (pharmacist / pathologist / senior staff) to check bot replies.

Queued: a random REVIEW_SAMPLE_PCT of AI-written replies, and always replies about critical values,
emergencies, medicine questions, and any reply the patient gave a 👎. Each is a `handoffs` row of type
`review` (no chat pause, no webhook ping: it is a quality queue, not an alert)."""
from __future__ import annotations

import random

from app import db
from app.config import settings

ALWAYS = ("emergency", "critical", "medicine_blocked", "feedback_down")


def reason_for(events: list[str], from_ai: bool, rnd: float | None = None) -> str:
    for e in events:
        for key in ALWAYS:
            if key in e:
                return key
    if from_ai and (random.random() if rnd is None else rnd) < settings.review_sample_pct / 100:
        return "random_sample"
    return ""


def queue(phone: str, reason: str, *, outbox_id: int | None = None, report_id: str | None = None,
          intent: str = "") -> int | None:
    if not reason:
        return None
    if outbox_id is not None and db.col("handoffs").find_one({"type": "review", "outbox_id": outbox_id}, {"_id": 1}):
        return None
    return db.insert("handoffs", {"phone": phone, "type": "review", "reason": reason, "outbox_id": outbox_id,
                                  "report_id": report_id, "intent": intent, "resolved": False})
