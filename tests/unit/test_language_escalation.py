"""Language matching (latest message wins) and escalation decided by code with verified contacts only."""
import pytest

from app.ai import escalation as E
from app.ai import guardrails as G
from app.ai.answer import answer_message
from app.config import settings
from tests.conftest import seed_report

PH = "919900000081"


@pytest.mark.parametrize("text,prev,lang", [
    ("Is my sugar normal?", [], "en"),
    ("mera sugar normal hai kya", [], "hinglish"),
    ("मेरी शुगर कैसी है?", [], "hi"),
    ("ok", ["mera sugar normal hai kya"], "hinglish"),     # no signal -> keep the conversation's language
    ("👍", ["मेरी शुगर कैसी है?"], "hi"),
    ("What about cholesterol?", ["mera sugar normal hai kya"], "en"),  # the latest message wins
])
def test_resolve_language(text, prev, lang):
    assert G.resolve_language(text, prev) == lang


def test_parse_model_answer_rejects_bad_fields():
    ma = E.parse_model_answer({"reply": "x", "escalation_reason": "made_up", "answer_source": "??"})
    assert ma.reply == "x" and ma.escalation_reason == "none"


def test_code_overrides_model_escalation():
    rep = {"structured": {"tests": [{"test": "TSH", "value": "13.4"}]}, "extraction": {"status": "completed"}}
    med = E.decide("which tablet should I take for thyroid?", E.ModelAnswer(reply="..."), rep)
    assert med.kind == "doctor" and med.reason == "medication"
    over = E.decide("is it bad?", E.ModelAnswer(reply="...", escalation_reason="unreadable_pages"), rep)
    assert over.reason != "unreadable_pages"  # the whole report was read: never blame "pages"
    none = E.decide("what is TSH?", E.ModelAnswer(reply="..."), rep)
    assert none.kind == "none"


def test_no_contact_block_without_verified_details(monkeypatch):
    for k in ("doctor_name", "doctor_phone", "hospital_name", "hospital_phone", "lab_phone"):
        monkeypatch.setattr(settings, k, "")
    assert E.contact_block("doctor", "en", PH) == ""
    assert E.contact_block("lab", "hinglish", PH) == ""


def test_contact_block_uses_report_doctor_then_env(monkeypatch):
    monkeypatch.setattr(settings, "lab_phone", "919811112222")
    assert "+91 98111 22222" in E.contact_block("lab", "en", PH) or "98111" in E.contact_block("lab", "en", PH)
    seed_report(PH)
    from app import db
    db.col("reports").update_one({"phone": PH}, {"$set": {"doctor_name": "Dr. Mehta", "doctor_phone": "919900011122"}})
    block = E.contact_block("doctor", "hi", PH)
    assert "Dr. Mehta" in block and "डॉक्टर" in block


def test_emergency_lines_only_configured_numbers(monkeypatch):
    monkeypatch.setattr(settings, "emergency_number", "")
    monkeypatch.setattr(settings, "hospital_phone", "")
    assert "112" not in E.emergency_lines("en")
    monkeypatch.setattr(settings, "emergency_number", "112")
    assert "112" in E.emergency_lines("hinglish")


async def test_medicine_request_gets_doctor_escalation_not_a_drug(fake_llm):
    seed_report(PH, "lipid_report.pdf")
    fake_llm.responder = lambda m, p: {"reply": "Take atorvastatin 10 mg at night.", "handoff": False,
                                       "language": "en", "used_tests": [], "can_answer": True,
                                       "answer_source": "general_knowledge", "escalation_reason": "none"}
    ans = await answer_message(PH, "which medicine for my cholesterol?")
    assert "atorvastatin" not in ans.reply.lower() and ans.escalation == "doctor"


async def test_abnormal_value_alone_does_not_escalate(fake_llm):
    seed_report(PH)
    fake_llm.responder = lambda m, p: {"reply": "Hemoglobin carries oxygen. Yours is slightly low.",
                                       "handoff": False, "language": "en", "used_tests": ["Hemoglobin"],
                                       "can_answer": True, "answer_source": "patient_report",
                                       "escalation_reason": "none"}
    ans = await answer_message(PH, "is my hemoglobin ok")
    assert ans.escalation == "none" and not any(e.startswith("escalation:") for e in ans.events)


async def test_wrong_language_reply_is_regenerated_once(fake_llm):
    seed_report(PH)
    replies = iter([
        {"reply": "Your hemoglobin is slightly low.", "handoff": False, "language": "en", "used_tests": [],
         "can_answer": True, "answer_source": "patient_report", "escalation_reason": "none"},
        {"reply": "Aapka hemoglobin thoda kam hai, ghabraiye mat.", "handoff": False, "language": "hinglish",
         "used_tests": [], "can_answer": True, "answer_source": "patient_report", "escalation_reason": "none"}])
    fake_llm.responder = lambda m, p: next(replies)
    ans = await answer_message(PH, "mera hemoglobin kyun kam hai")
    assert "thoda kam" in ans.reply and "language_mismatch:hinglish" in ans.events
