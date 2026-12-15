"""One WhatsApp number, several patients (a parent's phone used for the whole family).

Reports are always looked up by phone; when they belong to more than one person, the patient picks whose
report the chat is about (a list), and the choice is remembered. A newly delivered report becomes the
active one. Values of one person are never mixed into answers about another."""
from __future__ import annotations

import re

from app import db
from app.config import settings

SWITCH_RE = re.compile(r"^\s*(switch|change (?:person|patient|report)|other (?:person|patient)|doosr[ie] (?:report|"
                       r"vyakti)|dusr[ie] (?:ki )?report|दूसरी रिपोर्ट|किसी और की रिपोर्ट)\s*[.!?]*\s*$", re.I)


def person_key(rep: dict) -> str:
    return re.sub(r"[^a-z]", "", (rep.get("patient_name") or "").lower())


def set_active(phone: str, report_id: str) -> None:
    db.col("patients").update_one({"_id": phone}, {"$set": {"active_report_id": report_id},
                                                    "$unset": {"family_question": ""}}, upsert=True)


def scope(phone: str, reports: list[dict]) -> tuple[list[dict], bool]:
    """(reports of the person this chat is about, newest first; True if the patient must pick first)."""
    people = {person_key(r) for r in reports if person_key(r)}
    if len(people) <= 1:
        return reports, False
    p = db.col("patients").find_one({"_id": phone}, {"active_report_id": 1}) or {}
    active = next((r for r in reports if r["report_id"] == p.get("active_report_id")), None)
    if active is None:
        return reports, True
    key = person_key(active)
    return [r for r in reports if person_key(r) == key or not person_key(r)], False


def pick_list(reports: list[dict], lang: str) -> tuple[str, str, list[dict]]:
    """(body, button text, sections): one row per person, their latest report."""
    from app.ai.replies import nice_date
    seen: dict[str, dict] = {}
    for r in reports:
        seen.setdefault(person_key(r) or r["report_id"], r)
    rows = [{"id": f"person:{r['report_id']}",
             "title": ((r.get("patient_name") or "Report").split()[0].title() + " · " +
                       (nice_date(r.get("report_date")) or ""))[:24],
             "description": f"{settings.lab_name} report"[:72]} for r in list(seen.values())[:10]]
    body = {"hi": "इस नंबर पर एक से ज़्यादा लोगों की रिपोर्ट हैं। आप किसकी रिपोर्ट के बारे में पूछ रहे हैं?",
            "hinglish": "Is number par ek se zyada logon ki reports hain. Aap kiski report ke baare mein pooch rahe hain?"
            }.get(lang, "This number has reports for more than one person. Whose report is your question about?")
    button = {"hi": "चुनें", "hinglish": "Chuniye"}.get(lang, "Choose")
    return body, button, [{"title": "Reports", "rows": rows}]


def remember_question(phone: str, text: str, iid: str) -> None:
    if text.strip() and not iid:
        db.col("patients").update_one({"_id": phone}, {"$set": {"family_question": text[:2000]}})


def pending_question(phone: str) -> str:
    p = db.col("patients").find_one({"_id": phone}, {"family_question": 1}) or {}
    return p.get("family_question") or ""
