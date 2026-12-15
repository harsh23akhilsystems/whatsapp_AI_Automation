"""When a reply needs human help, and whose contact to show.

Separation of concerns:
  - The answer model writes the reply AND classifies it (can_answer, answer_source, escalation_reason).
  - `parse_model_answer` validates that JSON (pydantic) - unknown/missing fields fall back safely.
  - `decide` re-checks the model's decision in code against the question and the stored report, so an
    escalation is neither invented (e.g. "uncertain" when no used value is uncertain) nor missed
    (e.g. a medicine/dose request is always a doctor question).
  - Contacts come only from configuration (.env) and the report's upload fields; the model never writes
    names or numbers. Only the most relevant contact is shown: lab for report-reading problems, doctor
    for clinical judgement.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, field_validator

from app.ai import guardrails as G
from app.config import settings
from app.contacts.doctor_contact import escalation_block, format_phone, get_patient_doctor_contact

LAB_REASONS = ("missing_value", "unreadable_pages", "uncertain_value", "report_unreadable")
DOCTOR_REASONS = ("diagnosis", "medication", "symptoms", "clinical_judgement")
Reason = Literal["none", "missing_value", "unreadable_pages", "uncertain_value", "report_unreadable",
                 "diagnosis", "medication", "symptoms", "clinical_judgement"]


class ModelAnswer(BaseModel):
    reply: str = ""
    handoff: bool = False
    language: str = "en"
    used_tests: list[str] = []
    can_answer: bool = True
    answer_source: Literal["patient_report", "general_knowledge", "conversation", "none"] = "patient_report"
    escalation_reason: Reason = "none"

    @field_validator("answer_source", mode="before")
    @classmethod
    def _src(cls, v):  # noqa: ANN001
        return v if v in ("patient_report", "general_knowledge", "conversation", "none") else "patient_report"

    @field_validator("escalation_reason", mode="before")
    @classmethod
    def _reason(cls, v):  # noqa: ANN001
        return v if v in ("none", *LAB_REASONS, *DOCTOR_REASONS) else "none"

    @field_validator("used_tests", mode="before")
    @classmethod
    def _tests(cls, v):  # noqa: ANN001
        return [str(x) for x in (v or []) if isinstance(x, (str, int, float))][:20]


def parse_model_answer(data: dict) -> ModelAnswer:
    d = dict(data or {})
    d["reply"] = str(d.get("reply") or "").strip()
    d["handoff"] = bool(d.get("handoff"))
    return ModelAnswer.model_validate(d)


@dataclass
class Decision:
    kind: Literal["none", "lab", "doctor"]
    reason: str = "none"
    note: str = ""  # why code changed the model's decision (for events/logs)


def _uncertain_used(report: dict, used_tests: list[str]) -> bool:
    names = {u.lower().strip() for u in used_tests}
    return any(t.get("uncertain") and t.get("test", "").lower().strip() in names
               for t in (report.get("structured") or {}).get("tests", []))


def decide(question: str, ans: ModelAnswer, report: dict) -> Decision:
    reason, note = ans.escalation_reason, ""
    ex = report.get("extraction") or {}
    if G.asks_for_medicine(question) and reason not in DOCTOR_REASONS:
        reason, note = "medication", "code:medicine_request"
    if reason == "unreadable_pages" and ex.get("status") not in ("partially_completed", "failed"):
        reason, note = "missing_value", "code:no_unreadable_pages"
    if reason == "uncertain_value" and not _uncertain_used(report, ans.used_tests):
        reason, note = "none", "code:no_uncertain_value_used"
    if reason == "none" and _uncertain_used(report, ans.used_tests):
        reason, note = "uncertain_value", "code:uncertain_value_used"
    if reason == "none" and not ans.can_answer and ans.answer_source != "none":
        reason, note = "clinical_judgement", "code:ai_could_not_answer"
    if reason in DOCTOR_REASONS:
        return Decision("doctor", reason, note)
    if reason in LAB_REASONS:
        return Decision("lab", reason, note)
    return Decision("none", "none", note)


# ------------------------------------------------------------------ contacts ---

def doctor_contact(phone: str, report_id: str | None = None) -> dict:
    """Kept for callers of the old API: the verified record from app.contacts.doctor_contact."""
    c = get_patient_doctor_contact(phone, report_id)
    return {"name": c.name, "hospital": c.hospital, "address": c.address, "phone": c.mobile}


def lab_contact() -> dict:
    return {"name": settings.lab_name.strip(), "phone": format_phone(settings.lab_phone)}


def _t(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


def contact_block(kind: str, lang: str, phone: str, report_id: str | None = None) -> str:
    """Fixed, translated text with verified contact details only ("" for kind none)."""
    if kind == "lab":  # missing / unreadable results: the lab (if configured) AND the patient's doctor
        c = lab_contact()
        doc = escalation_block(get_patient_doctor_contact(phone, report_id), lang)
        if not c["phone"]:
            return doc
        return "\n\n".join(x for x in ["\n".join([
            _t(lang, "To check your report, please contact our laboratory team:",
               "रिपोर्ट की जाँच के लिए कृपया हमारी लैब टीम से संपर्क करें:",
               "Report verify karne ke liye hamari laboratory team se contact karein:"),
            _t(lang, "🏥 Lab: ", "🏥 लैब: ", "🏥 Lab: ") + c["name"],
            _t(lang, "📞 Contact: ", "📞 संपर्क नंबर: ", "📞 Contact: ") + c["phone"]]), doc] if x)
    if kind == "doctor":
        return escalation_block(get_patient_doctor_contact(phone, report_id), lang)
    return ""


def emergency_lines(lang: str) -> str:
    """Emergency instruction with only configured numbers."""
    num = (settings.emergency_number or "").strip()
    first = (_t(lang, f"⚠️ This sounds like an emergency. Please call {num} or go to the nearest hospital immediately.",
                f"⚠️ यह आपातकालीन स्थिति लगती है। कृपया तुरंत {num} पर कॉल करें या नज़दीकी अस्पताल जाएँ।",
                f"⚠️ Yeh emergency lag rahi hai. Please turant {num} par call karein ya nearest hospital jaayein.")
             if num else
             _t(lang, "⚠️ This sounds like an emergency. Please call your local emergency number or go to the "
                      "nearest hospital immediately.",
                "⚠️ यह आपातकालीन स्थिति लगती है। कृपया तुरंत अपने स्थानीय आपातकालीन नंबर पर कॉल करें या नज़दीकी "
                "अस्पताल जाएँ।",
                "⚠️ Yeh emergency lag rahi hai. Please turant apne local emergency number par call karein ya nearest "
                "hospital jaayein."))
    lines = [first, _t(lang, "Don't wait for a reply here.", "यहाँ जवाब का इंतज़ार न करें।",
                       "Yahan reply ka wait mat kijiye.")]
    hosp, hphone = settings.hospital_name.strip(), format_phone(settings.hospital_phone)
    if hphone:
        lines.append(f"🏥 {hosp + ': ' if hosp else ''}📞 {hphone}")
    return "\n".join(lines)
