"""Intent handlers: replies built by code from the report + knowledge base (fake AI, no network)."""
from __future__ import annotations

from app import db
from app.ai.answer import answer_message, bot_paused
from tests.conftest import seed_report
from tests.unit.test_understanding import row

PH = "919900000077"
LIPID = [row("Total Cholesterol", "302", "mg/dL", "< 200"), row("Triglycerides", "248", "mg/dL", "< 150"),
         row("HDL Cholesterol", "67", "mg/dL", "> 40"), row("LDL Cholesterol", "185", "mg/dL", "< 100"),
         row("VLDL Cholesterol", "50", "mg/dL", "< 30"), row("Non-HDL Cholesterol", "235", "mg/dL", "< 130"),
         row("Potassium", "6.9", "mmol/L", "3.5 - 5.1"), row("Vitamin D 25 Hydroxy", "18", "ng/mL", "30 - 100")]


def seed(rows=LIPID):
    seed_report(PH, "lipid_report.pdf", report_id="R-L")
    db.col("reports").update_one({"report_id": "R-L"}, {"$set": {"structured.tests": rows}})


async def test_merged_cholesterol_burst_matches_the_spec(fake_llm):
    seed()
    ans = await answer_message(PH, "mera cholestrol high h ya low\nnon- hdl cholesterol kitna h")
    assert ans.reply.startswith("Haan, aapka cholesterol *high* hai 🔴\n\n"
                                "• *Total Cholesterol:* 302 mg/dL (normal 200 se kam)\n"
                                "• *Non-HDL Cholesterol:* 235 mg/dL (normal 130 se kam)\n\n"
                                "Triglycerides aur LDL Cholesterol bhi high hain, isliye doctor se jald baat kar lijiye."
                                "\n\nKya madad karta hai:\n• Tala hua aur meetha kam karein\n• Roz 30 min walk\n"
                                "• Oats, daal, sabziyan, fal zyada")
    assert [b[0] for b in ans.buttons] == ["why:Total Cholesterol", "talk_lab"]  # diet tips are already in the answer
    assert not fake_llm.calls  # a lookup needs no AI


async def test_follow_up_uses_the_test_in_focus(fake_llm):
    seed()
    await answer_message(PH, "mera ldl kitna hai")
    ans = await answer_message(PH, "aur ye kitna hona chahiye?")
    assert ans.intent == "reference_range" and "LDL" in ans.reply and "100 mg/dL se kam" in ans.reply


async def test_test_not_in_report_is_said_plainly(fake_llm):
    seed()
    ans = await answer_message(PH, "what is my hba1c")
    assert "HbA1c" in ans.reply and "not part of this report" in ans.reply and not fake_llm.calls


async def test_critical_value_lookup_advises_today_and_alerts(fake_llm):
    seed()
    ans = await answer_message(PH, "potassium kitna hai")
    assert "6.9" in ans.reply and "aaj hi doctor" in ans.reply
    assert db.col("handoffs").find_one({"phone": PH, "type": "critical_value"})


async def test_diet_tips_come_from_the_reviewed_knowledge_base(fake_llm):
    seed()
    ans = await answer_message(PH, "Diet tips", interactive_id="diet:lipid")
    assert "• Cut down fried and sugary food" in ans.reply and "Tala hua" not in ans.reply
    assert not fake_llm.calls


async def test_medicine_question_refused_without_ai(fake_llm):
    seed()
    ans = await answer_message(PH, "cholesterol ki kaunsi dawai lu")
    assert "dawai" in ans.reply.lower() or "medicine" in ans.reply.lower()
    assert "statin" not in ans.reply.lower() and not fake_llm.calls


async def test_talk_to_lab_alerts_but_keeps_answering(fake_llm):
    seed()
    ans = await answer_message(PH, "lab se baat karni hai")
    assert ans.handoff and not bot_paused(PH)
    nxt = await answer_message(PH, "ldl kitna hai")
    assert "185" in nxt.reply


async def test_ai_down_explanation_falls_back_to_knowledge_base(fake_llm):
    from app.ai.llm import LLMError
    seed()
    fake_llm.responder = lambda m, p: LLMError("down")
    ans = await answer_message(PH, "vitamin d ka matlab kya hai")
    assert "18" in ans.reply and "fallback_kb" in ans.events


async def test_why_high_uses_knowledge_base_reasons_when_ai_down(fake_llm):
    from app.ai.llm import LLMError
    seed()
    fake_llm.responder = lambda m, p: LLMError("down")
    ans = await answer_message(PH, "why is my cholesterol high")
    assert ans.intent == "why_abnormal" and "•" in ans.reply and "fallback_kb" in ans.events
