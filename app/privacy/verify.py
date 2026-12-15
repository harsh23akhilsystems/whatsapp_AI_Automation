"""Optional identity check before report details are shared (VERIFY_MODE = off | last4 | dob).

  last4: the last 4 characters of the Report ID (printed on the report and in the report message)
  dob:   the patient's date of birth, when the lab sends `patient_dob` with the report (else last4)
A check is valid for VERIFY_VALID_DAYS per person; 3 wrong answers lock the chat for 30 minutes and alert
staff. Emergencies, "talk to the lab" and help never wait for this."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from app import alerts, audit, db
from app.config import settings

MAX_TRIES = 3


def _t(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


def mode_for(report: dict) -> str:
    if settings.verify_mode == "dob" and report.get("patient_dob"):
        return "dob"
    return "last4" if settings.verify_mode in ("last4", "dob") else "off"


def _state(phone: str) -> dict:
    p = db.col("patients").find_one({"_id": phone}, {"verify": 1}) or {}
    return p.get("verify") or {}


def needed(phone: str, report: dict) -> bool:
    if mode_for(report) == "off":
        return False
    at = (_state(phone).get("ok") or {}).get(report["report_id"])
    return not (at and db.utcnow() - at < timedelta(days=settings.verify_valid_days))


def waiting(phone: str) -> bool:
    return bool(_state(phone).get("asked"))


def locked(phone: str) -> bool:
    until = _state(phone).get("locked_until")
    return bool(until and until > db.utcnow())


def ask(phone: str, report: dict, question: str, lang: str) -> str:
    db.col("patients").update_one({"_id": phone}, {"$set": {"verify.asked": True, "verify.question": question[:2000],
                                                             "verify.report_id": report["report_id"]}})
    if mode_for(report) == "dob":
        return _t(lang, "For your privacy, please type the patient's date of birth (DD-MM-YYYY) before I share "
                        "report details.",
                  "आपकी गोपनीयता के लिए, रिपोर्ट की जानकारी से पहले मरीज़ की जन्मतिथि (DD-MM-YYYY) लिखें।",
                  "Aapki privacy ke liye, report ki details se pehle patient ki date of birth (DD-MM-YYYY) likhiye.")
    return _t(lang, "For your privacy, please type the last 4 characters of your Report ID (it's on the report "
                    "and in the report message) before I share report details.",
              "आपकी गोपनीयता के लिए, रिपोर्ट की जानकारी से पहले अपनी Report ID के आख़िरी 4 अक्षर लिखें।",
              "Aapki privacy ke liye, report ki details se pehle apni Report ID ke last 4 characters likhiye.")


def _norm_dob(s: str) -> str:
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d %b %Y", "%d %B %Y"):
        try:
            return datetime.strptime(s.strip(), fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


async def check(phone: str, report: dict, text: str, lang: str) -> tuple[bool, str, str]:
    """(ok, reply_if_not_ok, original_question_if_ok)."""
    st = _state(phone)
    if mode_for(report) == "dob":
        good = _norm_dob(text) and _norm_dob(text) == _norm_dob(str(report.get("patient_dob")))
    else:
        want = re.sub(r"[^0-9a-z]", "", report["report_id"].lower())[-4:]
        good = re.sub(r"[^0-9a-z]", "", text.lower())[-4:] == want and len(want) == 4
    if good:
        db.col("patients").update_one({"_id": phone}, {"$set": {f"verify.ok.{report['report_id']}": db.utcnow()},
                                                        "$unset": {"verify.asked": "", "verify.fails": "",
                                                                   "verify.question": ""}})
        audit.log("identity_verified", phone=phone, report_id=report["report_id"], details={"mode": mode_for(report)})
        return True, "", st.get("question") or ""
    fails = int(st.get("fails") or 0) + 1
    upd: dict = {"verify.fails": fails}
    audit.log("identity_check_failed", phone=phone, report_id=report["report_id"], details={"try": fails})
    if fails >= MAX_TRIES:
        upd |= {"verify.locked_until": db.utcnow() + timedelta(minutes=30), "verify.fails": 0}
        db.col("patients").update_one({"_id": phone}, {"$set": upd})
        await alerts.alert("human", phone, report_id=report["report_id"], reason="identity check failed 3 times")
        return False, _t(lang, "That didn't match 3 times, so I've paused report details for 30 minutes and asked the "
                               "lab team to contact you.",
                         "3 बार जानकारी मेल नहीं खाई, इसलिए 30 मिनट के लिए रिपोर्ट की जानकारी रोकी गई है। लैब टीम आपसे संपर्क करेगी।",
                         "3 baar match nahi hua, isliye 30 minute ke liye report details rok di gayi hain. Lab team aapse "
                         "contact karegi."), ""
    db.col("patients").update_one({"_id": phone}, {"$set": upd})
    return False, _t(lang, "That doesn't match, please check and type it again.",
                     "यह मेल नहीं खाता, कृपया जाँचकर फिर से लिखें।", "Ye match nahi hua, check karke dobara likhiye."), ""


def locked_reply(lang: str) -> str:
    return _t(lang, "Report details are paused for a short while for your privacy. The lab team will contact you.",
              "आपकी गोपनीयता के लिए रिपोर्ट की जानकारी कुछ समय के लिए रोकी गई है। लैब टीम आपसे संपर्क करेगी।",
              "Aapki privacy ke liye report details thodi der ke liye rok di gayi hain. Lab team aapse contact karegi.")
