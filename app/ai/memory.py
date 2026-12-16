"""Conversation memory backed by the `messages` collection (always scoped to one phone)."""
from __future__ import annotations

from pymongo import DESCENDING

from app import db


def save_message(phone: str, direction: str, text: str, msg_type: str = "text",
                 wa_message_id: str | None = None, meta: dict | None = None) -> int:
    return db.insert("messages", {"phone": phone, "direction": direction, "text": text, "msg_type": msg_type,
                                  "wa_message_id": wa_message_id, "meta": meta or {}})


HISTORY_MSG_CHARS = 300  # an earlier long list is context, not data: the report values are sent separately


def history(phone: str, turns: int, before_id: int | None = None) -> list[dict]:
    """Last `turns` messages as chat messages, oldest first, long ones shortened."""
    q: dict = {"phone": phone}
    if before_id is not None:
        q["_id"] = {"$lt": before_id}
    rows = list(db.col("messages").find(q).sort("_id", DESCENDING).limit(turns))
    out: list[dict] = []
    for r in reversed(rows):
        if r["direction"] == "in":
            content = r["text"] if r.get("msg_type", "text") == "text" else f"[patient sent a {r['msg_type']}]"
            out.append({"role": "user", "content": content[:HISTORY_MSG_CHARS]})
        else:
            out.append({"role": "assistant", "content": r["text"][:HISTORY_MSG_CHARS]})
    return out


def question_already_answered_with(phone: str, reply: str, lookback: int = 12) -> str | None:
    """The patient message that recently got this same reply, or None."""
    rows = list(db.col("messages").find({"phone": phone}, {"text": 1, "direction": 1}).sort("_id", DESCENDING).limit(lookback))
    start = reply.strip()[:600]  # a long reply is split into several messages
    for i, r in enumerate(rows):
        if start and r["direction"] == "out" and (r.get("text") or "").startswith(start):
            return next((x.get("text", "") for x in rows[i + 1:] if x["direction"] == "in"), None)
    return None


def user_texts(phone: str, turns: int) -> list[str]:
    rows = db.col("messages").find({"phone": phone, "direction": "in"}, {"text": 1}).sort("_id", DESCENDING).limit(turns)
    return [r.get("text", "") for r in rows]


def disclaimer_sent_today(phone: str) -> bool:
    today = db.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    return db.col("messages").find_one({"phone": phone, "direction": "out", "created_at": {"$gte": today},
                                        "meta.disclaimer": True}) is not None


def disclaimer_sent_for(phone: str, report_id: str) -> bool:
    """The "not a diagnosis" line is shown once per report (in the ready message or the first AI answer)."""
    return db.col("messages").find_one({"phone": phone, "direction": "out", "$or": [
        {"meta.disclaimer_report": report_id}, {"meta.disclaimer": True, "meta.report_id": report_id}]},
        {"_id": 1}) is not None
