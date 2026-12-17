"""DPDP: deletion requests handled by the lab, and "who has seen my data".

Patients can only read their data in the chat: a request to delete gets a fixed reply that points to the lab.
Erasure removes what THIS WhatsApp service holds about the number: chat messages, the copies of reports
(PDF, text, values), stored replies, alert texts and usage rows. It keeps only a suppression record
(consent = out, so nothing is sent again) and an audit entry with a hashed number. The lab's own medical
record (the lab software / database) is not touched: the patient is told to ask the lab for that."""
from __future__ import annotations

import hashlib
import re
from datetime import timedelta

from app import audit, db
from app.config import settings

ERASE_RE = re.compile(r"\b(delete|delte|delet|dlete|erase|remove|forget)\s+(all\s+)?(my|meri|mera)\s+(data|details|records?|information|info|"
                      r"chats?|reports?)\b|\bforget me\b|(mera|meri)\s+(data|details?|jaankari)\s+(delete|hatao|mitao|"
                      r"hata do|mita do)|डेटा\s*(हटाएं|हटाओ|डिलीट)|मेरी जानकारी (हटाएं|मिटाएं)", re.I)
ACCESS_RE = re.compile(r"who (has )?(seen|viewed|accessed|opened) my (data|report|chat)|access log|"
                       r"(mera|meri) (data|report) kis(ne| ne) dekh|मेरी रिपोर्ट किसने देखी", re.I)
STAFF_ACTIONS = ("staff_viewed_chat", "staff_opened_pdf", "staff_replied", "pdf_link_opened")


def _t(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


def phone_hash(phone: str) -> str:
    return hashlib.sha256(f"{settings.link_secret}|{phone}".encode()).hexdigest()[:16]


def read_only_reply(lang: str) -> str:
    """Patients can only read: nothing in the chat deletes or changes data."""
    return _t(lang, "In this chat you can only read your reports. I can't delete or change any data here. For a request about "
                    f"your data, please contact {settings.lab_name}.",
              "इस चैट में आप अपनी रिपोर्ट सिर्फ़ देख सकते हैं। मैं यहाँ कोई डेटा हटा या बदल नहीं सकता। अपने डेटा से जुड़े अनुरोध के लिए "
              f"कृपया {settings.lab_name} से संपर्क करें।",
              "Is chat mein aap apni reports sirf dekh sakte hain. Main yahan koi data delete ya change nahi kar sakta. Apne data "
              f"se judi request ke liye {settings.lab_name} se contact kijiye.")


def erase(phone: str, actor: str = "staff") -> dict:
    """For the lab only, after checking who is asking (docs/incident_runbook.md). Nothing in the chat calls this."""
    now = db.utcnow()
    from app.rag import store
    if store.enabled():
        store.erase_phone(phone)  # first: if Postgres is down this fails loudly, and nothing is reported as deleted
    counts = {
        "messages": db.col("messages").delete_many({"phone": phone}).deleted_count,
        "reports": db.col("reports").update_many(
            {"phone": phone}, {"$unset": {"pdf": "", "raw_text": "", "structured": "", "pages": "", "extraction": "",
                                          "patient_name": "", "doctor_name": "", "doctor_phone": "",
                                          "hospital_name": "", "hospital_address": "", "patient_dob": ""},
                               "$set": {"erased_at": now, "pdf_size": 0}}).modified_count,
        "outbox": db.col("outbox").update_many({"phone": phone}, {"$set": {"text": "", "payload": {}}}).modified_count,
        "handoffs": db.col("handoffs").update_many({"phone": phone},
                                                   {"$set": {"reason": "[erased]", "resolved": True}}).modified_count,
        "ai_usage": db.col("ai_usage").update_many({"phone": phone}, {"$unset": {"phone": ""}}).modified_count,
    }
    db.col("patients").replace_one({"_id": phone}, {"_id": phone, "created_at": now, "erased_at": now,
                                                    "consent": {"status": "out", "at": now, "source": "erasure"}},
                                    upsert=True)
    db.col("audit_log").update_many({"phone": phone}, {"$set": {"phone": None, "phone_hash": phone_hash(phone)}})
    audit.log("data_erased", actor=actor, details={"phone_hash": phone_hash(phone), **counts})
    return counts


def access_summary(phone: str, lang: str, days: int = 180) -> str:
    since = db.utcnow() - timedelta(days=days)
    rows = list(db.col("audit_log").find({"phone": phone, "action": {"$in": list(STAFF_ACTIONS)},
                                          "created_at": {"$gte": since}}).sort("_id", -1).limit(20))
    if not rows:
        return _t(lang, f"In the last {days} days, no {settings.lab_name} staff member has opened your chat or report "
                        "here. (The assistant itself reads your report only to answer your questions.)",
                  f"पिछले {days} दिनों में {settings.lab_name} के किसी स्टाफ़ ने यहाँ आपकी चैट या रिपोर्ट नहीं खोली।",
                  f"Pichle {days} din mein {settings.lab_name} ke kisi staff ne yahan aapki chat ya report nahi kholi.")
    lines = [f"• {r['created_at']:%d %b %Y}: {r['action'].replace('_', ' ')}" for r in rows]
    return _t(lang, f"Access to your data in the last {days} days:", f"पिछले {days} दिनों में आपके डेटा तक पहुँच:",
              f"Pichle {days} din mein aapke data ka access:") + "\n" + "\n".join(lines)
