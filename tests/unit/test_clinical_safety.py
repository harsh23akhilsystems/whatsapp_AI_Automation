"""Clinical safety (phase 3, section 3.1): number guard, critical protocol, emergency, review queue,
child / pregnancy wording, pathologist sign-off. Fake AI only."""
from __future__ import annotations

from datetime import date, timedelta

import yaml

from app import db, flow
from app.ai.answer import answer_message
from app.safety import critical, review, signoff
from tests.conftest import seed_report
from tests.unit.test_understanding import row

PH = "919900000401"
CRIT = [row("Potassium", "6.9", "mmol/L", "3.5 - 5.1"), row("Hemoglobin", "13.5", "g/dL", "12 - 16")]
CHILD_TEXT = "MY SMART LAB\nPatient: Aarav\nAge / Sex : 8 Years / M\nHemoglobin 13.5 g/dL 12 - 16\n"


def seed(rows=CRIT, raw_text: str | None = None, rid="R-S"):
    seed_report(PH, "lipid_report.pdf", report_id=rid)
    upd: dict = {"structured.tests": rows}
    if raw_text is not None:
        upd["raw_text"] = raw_text
    db.col("reports").update_one({"report_id": rid}, {"$set": upd})
    return rid


def llm_says(fake_llm, reply: str):
    fake_llm.responder = lambda m, p: ({"recommends_medicine": False} if p == "medicine_check" else
                                       {"reply": reply, "handoff": False, "language": "en", "used_tests": [],
                                        "answer_source": "report", "can_answer": True})


# ------------------------------------------------------------- number guard ---

async def test_invented_number_is_never_sent(fake_llm):
    seed()
    llm_says(fake_llm, "Your potassium is 4.2 mmol/L, which is fine.")  # 4.2 is not in the report
    ans = await answer_message(PH, "could my tiredness and weakness come from something in this report")
    assert "4.2" not in ans.reply
    assert any(e.startswith("ungrounded_numbers:4.2") for e in ans.events)


async def test_report_numbers_pass_the_guard(fake_llm):
    seed()
    llm_says(fake_llm, "Your potassium is 6.9 mmol/L, above the 3.5 - 5.1 range. Please speak to your doctor today.")
    ans = await answer_message(PH, "could my tiredness and weakness come from something in this report")
    assert "6.9 mmol/L" in ans.reply and not any(e.startswith("ungrounded") for e in ans.events)


# ------------------------------------------------------- critical protocol ---

async def test_critical_value_raises_alert_callback_and_audit_once(fake_llm):
    rid = seed()
    db.col("patients").update_one({"_id": PH}, {"$set": {"last_inbound_at": None}}, upsert=True)
    await flow.deliver_on_ready(rid)
    await flow.deliver_on_ready(rid)
    assert db.col("handoffs").count_documents({"type": "critical_value", "report_id": rid}) == 1
    (cb,) = list(db.col("handoffs").find({"type": "callback", "report_id": rid}))
    assert cb["due_at"] > db.utcnow() and "Potassium" in cb["reason"] and "6.9" not in cb["reason"]
    actions = [a["action"] for a in db.col("audit_log").find({"report_id": rid})]
    assert actions.count("critical_detected") == 1 and actions.count("critical_alert_sent") == 1


async def test_critical_value_asked_in_chat_is_calm_and_goes_to_review(fake_llm):
    seed()
    ans = await answer_message(PH, "is my potassium normal")
    assert "6.9" in ans.reply and "critical_discussed" in ans.events
    assert db.col("handoffs").find_one({"type": "callback", "report_id": "R-S"})
    low = ans.reply.lower()
    assert "doctor" in low and not any(w in low for w in ("you have ", "tablet", "dose"))


async def test_overdue_callbacks_are_listed():
    db.insert("handoffs", {"phone": PH, "type": "callback", "report_id": "R-X", "resolved": False,
                           "due_at": db.utcnow() - timedelta(minutes=1), "reason": "Call"})
    assert [c["report_id"] for c in critical.overdue_callbacks()] == ["R-X"]


def test_critical_limits_need_matching_units():
    from app.reports.catalog import critical_limit_hit
    assert critical_limit_hit("Potassium", 6.9, "mmol/L")
    assert not critical_limit_hit("Potassium", 6.9, "mg/dL")  # never compared across units
    assert not critical_limit_hit("Potassium", 5.5, "mmol/L")


# ---------------------------------------------------------------- emergency ---

async def test_emergency_words_get_emergency_reply_alert_audit_and_review(client, fake_llm):
    seed()
    r = await client.post("/simulator/send", json={"phone": PH, "text": "I have severe chest pain right now"})
    text = r.json()["outbox"][0]["text"]
    assert "112" in text and not fake_llm.calls
    assert db.col("handoffs").find_one({"phone": PH, "type": "emergency"})
    assert db.col("audit_log").find_one({"phone": PH, "action": "emergency_detected"})
    assert db.col("handoffs").find_one({"phone": PH, "type": "review", "reason": "emergency"})


async def test_medicine_question_is_refused_and_reviewed(client, fake_llm):
    seed()
    llm_says(fake_llm, "You can take Paracetamol 500 mg twice a day.")
    r = await client.post("/simulator/send", json={"phone": PH, "text": "can you explain in detail what I should do "
                                                                        "about my potassium level being high"})
    text = r.json()["outbox"][0]["text"]
    assert "Paracetamol" not in text and "500 mg" not in text


# ------------------------------------------------------------- review queue ---

def test_review_reasons():
    assert review.reason_for(["emergency"], from_ai=False) == "emergency"
    assert review.reason_for(["critical_discussed"], from_ai=False) == "critical"
    assert review.reason_for(["medicine_blocked:dose"], from_ai=True) == "medicine_blocked"
    assert review.reason_for(["source:report"], from_ai=True, rnd=0.01) == "random_sample"   # inside 5%
    assert review.reason_for(["source:report"], from_ai=True, rnd=0.50) == ""
    assert review.reason_for([], from_ai=False, rnd=0.0) == ""                              # code replies: no sample


def test_review_queue_once_per_reply():
    assert review.queue(PH, "random_sample", outbox_id=7)
    assert review.queue(PH, "feedback_down", outbox_id=7) is None
    assert db.col("handoffs").count_documents({"type": "review"}) == 1


# ------------------------------------------------- child / pregnancy wording ---

async def test_child_report_gets_paediatric_note_once(fake_llm):
    seed([row("Hemoglobin", "10.1", "g/dL", "12 - 16")], raw_text=CHILD_TEXT)
    a1 = await answer_message(PH, "is my hemoglobin normal")
    from app.conversation import deliver
    await deliver(PH, a1, "is my hemoglobin normal")
    assert "child's report" in a1.reply and "paediatrician" in a1.reply
    a2 = await answer_message(PH, "is my hemoglobin normal")
    assert "child's report" not in a2.reply


async def test_pregnancy_question_gets_pregnancy_note(fake_llm):
    seed([row("Hemoglobin", "10.1", "g/dL", "12 - 16")], raw_text="Age / Sex : 29 Years / F\n")
    ans = await answer_message(PH, "I am pregnant, is my hemoglobin normal?")
    assert "during pregnancy" in ans.reply


async def test_adult_report_gets_no_population_note(fake_llm):
    seed([row("Hemoglobin", "10.1", "g/dL", "12 - 16")], raw_text="Age / Sex : 45 Years / M\n")
    ans = await answer_message(PH, "is my hemoglobin normal")
    assert not any(e.startswith("population_note") for e in ans.events)


def test_population_profile_parsing():
    from app.safety.population import profile
    assert profile({"raw_text": "Age / Sex : 8 Years / M"}) == {"age_years": 8.0, "sex": "male", "pregnant": False}
    assert profile({"raw_text": "Age: 6 Months  Gender: Female"})["age_years"] == 0.5
    assert profile({"raw_text": "Age/Gender : 31 Y / F  Clinical: ANC 2nd trimester"})["pregnant"]
    assert profile({"patient_age": 40, "patient_sex": "male", "raw_text": ""})["age_years"] == 40


# ------------------------------------------------------- pathologist sign-off ---

def test_signoff_missing_signed_and_stale(tmp_path, monkeypatch):
    kb, crit = tmp_path / "kb.yaml", tmp_path / "crit.yaml"
    monkeypatch.setattr(signoff, "FILES", {"knowledge base": kb, "critical value limits": crit})
    kb.write_text(yaml.safe_dump({"version": 1, "reviewed_by": "", "reviewed_on": ""}))
    crit.write_text(yaml.safe_dump({"reviewed_by": "Dr. P", "reviewed_on": "2026-12-01", "rules": []}))
    found = signoff.problems(date(2026, 12, 15))
    assert len(found) == 1 and "knowledge base" in found[0]
    kb.write_text(yaml.safe_dump({"version": 1, "reviewed_by": "Dr. P", "reviewed_on": "2025-01-01"}))
    assert "due for re-review" in signoff.problems(date(2026, 12, 15))[0]


def test_shipped_files_are_flagged_until_the_pathologist_signs():
    assert len(signoff.problems()) == 2  # remove this test once both files are signed off
