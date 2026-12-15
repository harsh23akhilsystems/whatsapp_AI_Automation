"""Reply guarantee: every inbound message must end as replied, merged (answered together with the next
message), staff (a person has the chat), ignored (a reaction) or fallback. Anything still open after
REPLY_WATCHDOG_MINUTES raises a staff alert, so no patient is left without an answer unnoticed."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from app import alerts, db
from app.config import settings
from app.utils import mask_phone

log = logging.getLogger("labbot.guarantee")


def close_open(phone: str, outcome: str) -> int:
    return db.col("messages").update_many(
        {"phone": phone, "direction": "in", "pending_reply": True},
        {"$set": {"outcome": outcome, "outcome_at": db.utcnow()}, "$unset": {"pending_reply": ""}}).modified_count


async def check_unanswered(now: datetime | None = None) -> int:
    cutoff = (now or db.utcnow()) - timedelta(minutes=settings.reply_watchdog_minutes)
    rows = list(db.col("messages").find({"direction": "in", "pending_reply": True, "created_at": {"$lt": cutoff}},
                                        {"phone": 1}))
    for phone in sorted({r["phone"] for r in rows}):
        log.error("inbound message(s) from %s have no reply after %s min", mask_phone(phone),
                  settings.reply_watchdog_minutes)
        await alerts.alert("unanswered", phone, reason="message(s) with no reply: please answer from the admin page")
        db.col("messages").update_many({"phone": phone, "direction": "in", "pending_reply": True,
                                        "created_at": {"$lt": cutoff}},
                                       {"$set": {"outcome": "alerted", "outcome_at": db.utcnow()},
                                        "$unset": {"pending_reply": ""}})
    return len(rows)
