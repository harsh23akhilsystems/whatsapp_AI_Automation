"""Different questions must get different answers (real chats, Dec 2026): the bot reads the whole message, not one
keyword of it."""
from __future__ import annotations

import pytest

from app import db
from app.ai import memory
from app.ai.answer import answer_message
from app.ai.llm import LLMError
from app.understanding.coverage import same_question
from tests.unit.test_live_chat_bugs import PH, REPORT, seed


async def ask(text: str, rid: str = ""):
    """One turn, stored like the real chat (so "already sent" and "previous message" work)."""
    memory.save_message(PH, "in", text)
    ans = await answer_message(PH, text, interactive_id=rid)
    for part in ans.parts or [ans.reply]:
        memory.save_message(PH, "out", part, meta={"intent": ans.intent})
    return ans


@pytest.fixture(autouse=True)
def report(fake_llm):
    seed(name="Rahul Sharma", tests=REPORT, phone=PH)
    fake_llm.responder = lambda m, p: {"reply": "AI answer to: " + m[-1]["content"].split("</patient")[0][-40:],
                                       "answer_source": "patient_report"}


async def test_short_detailed_and_two_year_summary_are_three_answers(fake_llm):
    short = (await ask("i want to a 2 min summary of the report")).reply
    long = (await ask("i want 10 min summary")).reply
    years = (await ask("i want my 2 year health summary")).reply
    plain = (await ask("summary")).reply
    assert len({short, long, years, plain}) == 4 and not fake_llm.calls
    assert "The main thing to look at" in short and len(short) < 400
    assert "normal 4.0 - 5.6" in long and "All normal" in long and len(long) > len(short)
    assert "only one report" in years  # honest: there is nothing to compare with


async def test_two_year_summary_compares_when_there_is_an_older_report(fake_llm):
    older = [dict(r) for r in REPORT]
    older[0]["value"] = "7.2"
    db.insert("reports", {"report_id": "OLD", "phone": PH, "patient_name": "Rahul Sharma", "report_date": "2026-01-10",
                          "raw_text": "x", "structured": {"tests": older}, "created_at": db.utcnow().replace(year=2025)})
    ans = await ask("i want my 2 year health summary")
    assert ans.intent == "trend" and "7.2 → 8.1" in ans.reply


async def test_my_name_is_not_answered_with_the_last_test(fake_llm):
    await ask("vitamin d kitna hai")
    fake_llm.router = lambda m: {"intent": "report_info", "tests": []}
    ans = await ask("what is the my name")
    assert "Rahul Sharma" in ans.reply and "Vitamin" not in ans.reply
    seen = fake_llm.sent("route")[-1][-1]["content"]
    assert "MESSAGE: what is the my name" in seen and "PREVIOUS MESSAGE: vitamin d kitna hai" in seen
    assert (await ask("is it high?")).used_tests == ["Vitamin D 25 Hydroxy"]  # a real follow-up still works


async def test_food_question_is_answered_for_that_food(fake_llm):
    tips = await ask("what should i eat")
    assert "sugar" in tips.reply and not fake_llm.calls
    fake_llm.router = lambda m: {"intent": "diet_lifestyle", "tests": []}
    for text in ("can i eat mango daily", "what i should not eat"):
        ans = await ask(text)
        assert ans.reply.startswith("AI answer to:") and ans.intent == "diet_lifestyle", text
        assert text in fake_llm.sent()[-1][-1]["content"]


async def test_same_fixed_reply_is_not_sent_twice_for_a_new_question(fake_llm):
    first = await ask("what is this")
    again = await ask("explain my report")
    assert again.reply != first.reply and any(e.startswith("repeat_avoided") for e in again.events)
    assert "Do not repeat it" in fake_llm.sent()[-1][-1]["content"]


async def test_the_same_question_and_taps_may_repeat(fake_llm):
    assert (await ask("summary")).reply == (await ask("see summary")).reply
    assert (await ask("See summary", rid="summary")).reply == (await ask("See summary", rid="summary")).reply
    assert (await ask("hba1c kitna hai")).reply == (await ask("mera hba1c kitna hai")).reply
    assert not fake_llm.calls and not same_question("what is this", "explain my report")


async def test_ai_down_still_replies(fake_llm):
    fake_llm.router = lambda m: LLMError("down")
    fake_llm.responder = lambda m, p: LLMError("down")
    await ask("what is this")
    assert (await ask("explain my report")).reply
    assert "sugar" in (await ask("what should i eat for my office party")).reply  # the tips, not silence


@pytest.mark.parametrize("text", ["emergency chest pain ho raha hai papa ko", "which medicine should i take for my office trip"])
async def test_the_small_model_cannot_override_safety(fake_llm, text):
    fake_llm.router = lambda m: {"intent": "off_topic", "tests": []}
    assert (await ask(text)).intent in ("emergency", "medicine_question") and not fake_llm.sent("route")


async def test_delete_and_doctor_address_requests_with_typos(fake_llm):
    ans = await ask("i want you to delte my records")
    assert ans.intent in ("erase", "erase_request") and ans.buttons[0][0] == "erase:yes"
    fake_llm.router = lambda m: {"intent": "erase_request", "tests": []}
    ans = await ask("plz wipe evrything u hold")
    assert ans.intent == "erase_request" and ans.buttons[0][0] == "erase:yes"
    assert db.col("reports").count_documents({"phone": PH})  # only asks, deletes nothing
    assert (await ask("send doctors adress")).intent == "doctor_contact"
