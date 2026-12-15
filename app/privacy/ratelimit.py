"""Per-number inbound rate limit (RATE_LIMIT_PER_MIN). Over the limit the patient gets one short notice
(at most every 10 minutes); the extra messages are stored and marked, never silently lost."""
from __future__ import annotations

from datetime import timedelta

from app import db
from app.config import settings


def over_limit(phone: str) -> bool:
    if settings.rate_limit_per_min <= 0:
        return False
    since = db.utcnow() - timedelta(minutes=1)
    n = db.col("messages").count_documents({"phone": phone, "direction": "in", "created_at": {"$gte": since}})
    return n > settings.rate_limit_per_min


def should_notify(phone: str) -> bool:
    since = db.utcnow() - timedelta(minutes=10)
    return db.col("messages").find_one({"phone": phone, "direction": "out", "meta.kind": "rate_limited",
                                        "created_at": {"$gte": since}}, {"_id": 1}) is None


def notice(lang: str) -> str:
    return {"hi": "आप बहुत तेज़ी से मैसेज भेज रहे हैं 🙂 एक मिनट रुककर अपना सवाल एक मैसेज में भेजें।",
            "hinglish": "Aap bahut jaldi messages bhej rahe hain 🙂 Ek minute ruk kar apna sawal ek message mein bhejiye."
            }.get(lang, "You're sending messages very fast 🙂 Please wait a minute and send your question in one message.")
