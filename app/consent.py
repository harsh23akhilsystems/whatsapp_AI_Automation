"""WhatsApp consent (DPDP): proactive messages only to numbers that opted in; "STOP" opts out.

Stored on the patient: patients.consent = {status: in|out, at, source}. Every change is also audited.
Replies to a patient who writes to us are always allowed (they started the conversation); consent
controls what WE start: report templates, reminders.
"""
from __future__ import annotations

import re

from app import audit, db
from app.config import settings

STOP_RE = re.compile(r"^\s*(stop|unsubscribe|opt ?out|band karo|messages? band karo|mat bhejo|रोकें|बंद करो|बंद करें)"
                     r"\s*[.!]*\s*$", re.I)
START_RE = re.compile(r"^\s*(start|subscribe|opt ?in|chalu karo|शुरू करें|शुरू करो)\s*[.!]*\s*$", re.I)


def record(phone: str, status: str, source: str, actor: str = "system") -> None:
    assert status in ("in", "out")
    now = db.utcnow()
    db.col("patients").update_one({"_id": phone}, {"$set": {"consent": {"status": status, "at": now, "source": source}},
                                                    "$setOnInsert": {"created_at": now}}, upsert=True)
    audit.log(f"consent_{status}", phone=phone, actor=actor, details={"source": source})


def status(phone: str) -> str:
    p = db.col("patients").find_one({"_id": phone}, {"consent": 1}) or {}
    return (p.get("consent") or {}).get("status", "unknown")


def may_message(phone: str) -> bool:
    """May we START a conversation (template) with this number?"""
    st = status(phone)
    if st == "out":
        return False
    return st == "in" or not settings.consent_required


def keyword(text: str) -> str:
    """'stop' | 'start' | ''"""
    if STOP_RE.match(text or ""):
        return "stop"
    if START_RE.match(text or ""):
        return "start"
    return ""


def reply(kind: str, lang: str) -> str:
    t = {"stop": {"en": f"Done. You won't get any more report messages from {settings.lab_name} on WhatsApp. "
                        "Send START anytime to turn them back on.",
                  "hi": f"ठीक है। अब आपको {settings.lab_name} से WhatsApp पर रिपोर्ट के मैसेज नहीं आएँगे। "
                        "फिर से चालू करने के लिए START भेजें।",
                  "hinglish": f"Theek hai. Ab aapko {settings.lab_name} se WhatsApp par report ke messages nahi aayenge. "
                              "Wapas chalu karne ke liye START bhejiye."},
         "start": {"en": f"Welcome back 🙂 You'll get your {settings.lab_name} reports here on WhatsApp.",
                   "hi": f"फिर से स्वागत है 🙂 आपकी {settings.lab_name} रिपोर्ट यहीं WhatsApp पर आएँगी।",
                   "hinglish": f"Welcome back 🙂 Aapki {settings.lab_name} reports yahin WhatsApp par aayengi."}}
    return t[kind].get(lang, t[kind]["en"])
