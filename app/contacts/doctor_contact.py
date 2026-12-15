"""The patient's assigned doctor: one central, verified lookup (never written by the AI).

Where the data lives (audit, see README "Doctor contact"):
  reports.doctor_name / doctor_phone / hospital_name / hospital_address  - sent with the report at upload
      (lab upload form or POST /reports/ingest). This is the patient <-> doctor link: the report that
      was uploaded for THIS phone number.
  .env DOCTOR_NAME / DOCTOR_PHONE / HOSPITAL_NAME / HOSPITAL_ADDRESS  - the lab's explicitly configured
      default doctor, used only when none of this patient's reports names a doctor.

Order: the report being discussed -> this patient's most recent report that names a doctor -> the
configured default. A record is always taken WHOLE from one source: a report's doctor is never mixed
with the default doctor's number, and a hospital/lab phone is never shown as the doctor's mobile.
Every query is filtered by the patient's own phone number, so no one sees another patient's doctor.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field

from app import db
from app.config import settings
from app.utils import mask_phone, record_error

log = logging.getLogger("labbot.doctor")
FIELDS = ("doctor_name", "doctor_phone", "hospital_name", "hospital_address")


@dataclass
class DoctorContact:
    name: str = ""
    hospital: str = ""
    address: str = ""
    mobile: str = ""             # formatted, e.g. +91 98765 43210
    source: str = "none"         # report:<id> | default | none
    missing: list[str] = field(default_factory=list)

    @property
    def found(self) -> bool:
        return self.source != "none"


def format_phone(p: str) -> str:
    d = "".join(ch for ch in (p or "") if ch.isdigit())
    if len(d) == 10:
        d = "91" + d
    return f"+91 {d[2:7]} {d[7:]}" if len(d) == 12 and d.startswith("91") else (f"+{d}" if d else "")


def _doctor_name(n: str) -> str:
    n = (n or "").strip()
    if n and not n.lower().startswith(("dr", "डॉ")):
        n = "Dr. " + n
    return n


def _names_a_doctor(r: dict) -> bool:
    return bool((r.get("doctor_name") or "").strip() or (r.get("doctor_phone") or "").strip())


def _from(rec: dict, source: str) -> DoctorContact:
    c = DoctorContact(_doctor_name(rec.get("doctor_name", "")), (rec.get("hospital_name") or "").strip(),
                      (rec.get("hospital_address") or "").strip(), format_phone(rec.get("doctor_phone", "")), source)
    c.missing = [f for f, v in (("doctor_name", c.name), ("doctor_phone", c.mobile), ("hospital_name", c.hospital),
                                ("hospital_address", c.address)) if not v]
    return c


def _default() -> dict:
    return {"doctor_name": settings.doctor_name, "doctor_phone": settings.doctor_phone,
            "hospital_name": settings.hospital_name, "hospital_address": settings.hospital_address}


def get_patient_doctor_contact(phone: str, report_id: str | None = None) -> DoctorContact:
    """Verified doctor details for THIS patient (by their own phone number), or an empty record."""
    proj = {f: 1 for f in FIELDS} | {"report_id": 1}
    rec = None
    if report_id:
        rec = db.col("reports").find_one({"phone": phone, "report_id": report_id}, proj)
        rec = rec if rec and _names_a_doctor(rec) else None
    if rec is None:
        rows = db.col("reports").find({"phone": phone}, proj).sort([("report_date", -1), ("created_at", -1)]).limit(20)
        rec = next((r for r in rows if _names_a_doctor(r)), None)
    if rec is not None:
        c = _from(rec, f"report:{rec.get('report_id')}")
    elif _names_a_doctor(_default()):  # explicitly configured by the lab, never guessed
        c = _from(_default(), "default")
    else:
        c = DoctorContact(source="none", missing=list(FIELDS))
    _log_missing(phone, c)
    return c


def _log_missing(phone: str, c: DoctorContact) -> None:
    """Missing mapping -> error_log once per source and field set (no names or numbers logged)."""
    if not c.missing:
        return
    msg = f"source={c.source} patient={mask_phone(phone)} missing={','.join(c.missing)}"
    if db.col("error_log").find_one({"source": "doctor_contact", "message": msg}, {"_id": 1}):
        return
    log.warning("doctor contact incomplete: %s", msg)
    record_error("doctor_contact", msg)


# ------------------------------------------------------------------ text ---

def _t(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


def doctor_block(c: DoctorContact, lang: str, *, lead: str = "") -> str:
    """The 4 fields in the patient's language. Missing fields are said to be missing, never filled in."""
    if not c.found:
        return _t(lang, "Your doctor's details were not shared with us along with your report, so I can't give "
                        "them. I have not guessed any name or number.",
                  "आपकी रिपोर्ट के साथ डॉक्टर की जानकारी हमें नहीं दी गई थी, इसलिए मैं उसे नहीं बता सकता। "
                  "मैंने कोई नाम या नंबर अंदाज़े से नहीं लिखा है।",
                  "Aapki report ke saath doctor ki details hamein nahi di gayi thi, isliye main woh nahi bata sakta. "
                  "Maine koi naam ya number andaze se nahi likha hai.")
    na = _t(lang, "not on record", "उपलब्ध नहीं", "available nahi")
    lines = [lead] if lead else []
    lines += [_t(lang, "👨‍⚕️ Doctor: ", "👨‍⚕️ डॉक्टर: ", "👨‍⚕️ Doctor: ") + (c.name or na),
              _t(lang, "🏥 Hospital: ", "🏥 अस्पताल: ", "🏥 Hospital: ") + (c.hospital or na),
              _t(lang, "📍 Address: ", "📍 पता: ", "📍 Address: ") + (c.address or na),
              _t(lang, "📞 Mobile: ", "📞 मोबाइल नंबर: ", "📞 Mobile: ") + (c.mobile or na)]
    return "\n".join(lines)


def direct_answer(c: DoctorContact, lang: str) -> str:
    """Reply to "doctor ka number batao" and similar."""
    if not c.found:
        return doctor_block(c, lang)
    lead = _t(lang, "Here are your assigned doctor's contact details:", "आपके डॉक्टर की जानकारी:",
              "Bilkul, aapke assigned doctor ki details ye hain:")
    return doctor_block(c, lang, lead=lead + "\n")


def escalation_block(c: DoctorContact, lang: str) -> str:
    """Appended when the AI cannot (or must not) answer: who to ask instead."""
    if not c.found:
        return ""
    lead = _t(lang, "For this, please speak to your doctor:", "इसके लिए कृपया अपने डॉक्टर से बात करें:",
              "Iske liye please apne doctor se baat karein:")
    return doctor_block(c, lang, lead=lead + "\n")
