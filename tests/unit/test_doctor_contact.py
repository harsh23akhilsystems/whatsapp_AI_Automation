"""The patient's assigned doctor: verified details from the database, never written by the AI."""
from __future__ import annotations

from app import db
from app.ai.answer import answer_message
from app.ai.llm import LLMError
from app.config import settings
from app.contacts.doctor_contact import get_patient_doctor_contact
from tests.conftest import seed_report

A, B = "919900000101", "919900000102"
MEHTA = {"doctor_name": "Anil Mehta", "doctor_phone": "919876543210", "hospital_name": "City Care Hospital",
         "hospital_address": "12 MG Road, Pune 411001"}
RAO = {"doctor_name": "Dr. Sunita Rao", "doctor_phone": "919811122233", "hospital_name": "Sunrise Clinic",
       "hospital_address": "4 Park Street, Kolkata 700016"}
BAD_REPLY = {"reply": "I'm sorry, I don't have doctor contact details. The lab team can help you with that. Your "
                      "doctor's number is usually on your prescription or the appointment slip.",
             "handoff": False, "language": "en", "used_tests": [], "can_answer": False,
             "answer_source": "general_knowledge", "escalation_reason": "none"}


def seed(phone=A, doctor=MEHTA, fixture="lipid_report.pdf", rid=None):
    rid = seed_report(phone, fixture, report_id=rid)
    db.col("reports").update_one({"report_id": rid}, {"$set": doctor})
    return rid


def no_default(monkeypatch):
    for k in ("doctor_name", "doctor_phone", "hospital_name", "hospital_address", "hospital_phone", "lab_phone"):
        monkeypatch.setattr(settings, k, "")


async def test_1_tell_me_dr_mobile_no(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed()
    ans = await answer_message(A, "Tell me dr. mobile no.")
    assert "📞 Mobile: +91 98765 43210" in ans.reply and "👨‍⚕️ Doctor: Dr. Anil Mehta" in ans.reply
    assert "🏥 Hospital: City Care Hospital" in ans.reply and "📍 Address: 12 MG Road, Pune 411001" in ans.reply
    assert "don't have" not in ans.reply and not fake_llm.calls  # from the database, no AI


async def test_2_hinglish(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed()
    ans = await answer_message(A, "Doctor ka number batao.")
    assert ans.reply.startswith("Bilkul, aapke assigned doctor ki details ye hain:")
    assert "+91 98765 43210" in ans.reply and ans.language == "hinglish"


async def test_3_hindi(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed()
    ans = await answer_message(A, "डॉक्टर का मोबाइल नंबर बताइए।")
    assert ans.reply.startswith("आपके डॉक्टर की जानकारी:")
    assert "👨‍⚕️ डॉक्टर: Dr. Anil Mehta" in ans.reply and "📞 मोबाइल नंबर: +91 98765 43210" in ans.reply
    assert "📍 पता: 12 MG Road" in ans.reply


async def test_4_answerable_question_has_no_contact_block(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed()
    ans = await answer_message(A, "ldl kitna hai")
    assert "LDL" in ans.reply and "📞" not in ans.reply and "Dr. Anil Mehta" not in ans.reply


async def test_5_medicine_dose_escalates_with_verified_details(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed()
    ans = await answer_message(A, "cholesterol ki kaunsi dawai lu aur kitni dose")
    assert "Dr. Anil Mehta" in ans.reply and "+91 98765 43210" in ans.reply
    assert "statin" not in ans.reply.lower() and not fake_llm.calls


async def test_6_unanswerable_question_shows_doctor_and_drops_the_ai_claim(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed()
    fake_llm.responder = lambda m, p: BAD_REPLY
    ans = await answer_message(A, "Can I travel by air next week with these results?")
    assert "Dr. Anil Mehta" in ans.reply and "+91 98765 43210" in ans.reply
    assert "don't have doctor contact" not in ans.reply and "prescription" not in ans.reply
    assert "lab team can help" not in ans.reply
    # the AI is down: still the doctor's details, never silence
    fake_llm.responder = lambda m, p: LLMError("down")
    ans = await answer_message(A, "Can I travel by air next week with these results?")
    assert "+91 98765 43210" in ans.reply


async def test_7_no_assigned_doctor_is_honest(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed_report(A, "lipid_report.pdf")
    ans = await answer_message(A, "Doctor ka number batao")
    assert "doctor ki details hamein nahi di gayi" in ans.reply and "+91" not in ans.reply
    assert "Dr." not in ans.reply
    assert db.col("error_log").find_one({"source": "doctor_contact"})  # missing mapping logged


async def test_7b_configured_default_doctor_only_when_explicit(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed_report(A, "lipid_report.pdf")
    monkeypatch.setattr(settings, "hospital_phone", "911234567890")  # a hospital line is NOT a doctor
    assert not get_patient_doctor_contact(A).found
    monkeypatch.setattr(settings, "doctor_name", "Dr. Default")
    monkeypatch.setattr(settings, "doctor_phone", "919000000001")
    c = get_patient_doctor_contact(A)
    assert c.source == "default" and c.mobile == "+91 90000 00001"


async def test_8_each_patient_gets_only_their_own_doctor(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed(A, MEHTA)
    seed(B, RAO)
    a = await answer_message(A, "Give me my doctor's contact details.")
    b = await answer_message(B, "Give me my doctor's contact details.")
    assert "Mehta" in a.reply and "Rao" not in a.reply and "98111" not in a.reply
    assert "Rao" in b.reply and "Mehta" not in b.reply and "98765" not in b.reply


async def test_9_missing_address_is_said_not_invented(fake_llm, monkeypatch):
    no_default(monkeypatch)
    monkeypatch.setattr(settings, "hospital_address", "SHOULD NOT APPEAR")  # default doctor's, not this one's
    seed(A, {"doctor_name": "Anil Mehta", "doctor_phone": "919876543210", "hospital_name": "", "hospital_address": ""})
    ans = await answer_message(A, "How can I contact my doctor?")
    assert "📞 Mobile: +91 98765 43210" in ans.reply
    assert "📍 Address: not on record" in ans.reply and "🏥 Hospital: not on record" in ans.reply
    assert "SHOULD NOT APPEAR" not in ans.reply


async def test_9b_report_doctor_never_mixed_with_default_number(fake_llm, monkeypatch):
    no_default(monkeypatch)
    monkeypatch.setattr(settings, "doctor_phone", "919000000001")
    seed(A, {"doctor_name": "Anil Mehta", "doctor_phone": "", "hospital_name": "City Care Hospital"})
    c = get_patient_doctor_contact(A)
    assert c.name == "Dr. Anil Mehta" and c.mobile == "" and "doctor_phone" in c.missing


async def test_10_language_follows_the_latest_message(fake_llm, monkeypatch):
    no_default(monkeypatch)
    seed()
    hi = await answer_message(A, "डॉक्टर का नंबर बताइए")
    hg = await answer_message(A, "doctor ka mobile no. do")
    en = await answer_message(A, "What is my doctor's number?")
    assert "मोबाइल नंबर" in hi.reply and hg.reply.startswith("Bilkul") and en.reply.startswith("Here are")
    assert all("+91 98765 43210" in x.reply for x in (hi, hg, en))


async def test_direct_request_works_while_report_is_still_processing(fake_llm, monkeypatch):
    no_default(monkeypatch)
    rid = seed()
    db.col("reports").update_one({"report_id": rid}, {"$set": {"extraction.status": "processing",
                                                               "extraction.total_pages": 5}})
    ans = await answer_message(A, "Mujhe doctor se baat karni hai")
    assert "+91 98765 43210" in ans.reply


async def test_upload_accepts_hospital_address(client, fake_llm, sample_pdf):
    from tests.unit.test_console import LH  # noqa: F401 - same lab key header as the console tests
    r = await client.post("/reports/ingest", headers=LH, data={
        "phone": A, "doctor_name": "Anil Mehta", "doctor_phone": "9876543210", "hospital_name": "City Care",
        "hospital_address": "12 MG Road, Pune"}, files={"pdf_file": ("r.pdf", sample_pdf.read_bytes(), "application/pdf")})
    assert r.status_code == 200, r.text
    c = get_patient_doctor_contact(A)
    assert c.address == "12 MG Road, Pune" and c.mobile == "+91 98765 43210"
