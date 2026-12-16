"""The bugs of the live chat of Dec 2026, one test each, then the whole chat replayed with token counts.

Report: 15 tests = 6 normal, 4 slightly out, 5 need attention (Sugar, Vitamins, Iron, Salts)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app import db, flow
from app.ai import llm as llm_mod
from app.ai import memory
from app.ai.answer import answer_message, load_system_prompt
from app.config import settings
from tests.unit.test_phase4_answers import Chat, replies, row, seed

PH = "919900000088"
REPORT = [row("HbA1c", "8.1", "%", "4.0 - 5.6", ""), row("Fasting Blood Sugar", "156", "mg/dL", "70 - 100", ""),
          row("Post Prandial Blood Sugar", "238", "mg/dL", "70 - 140", ""),
          row("Vitamin D 25 Hydroxy", "14.2", "ng/mL", "30 - 100", ""), row("Vitamin B12", "190", "pg/mL", "211 - 911", ""),
          row("Iron", "35", "µg/dL", "60 - 170", ""), row("Ferritin", "18", "ng/mL", "20 - 250", ""),
          row("Sodium", "133", "mmol/L", "136 - 145", ""), row("Chloride", "94", "mmol/L", "98 - 107", ""),
          row("Potassium", "4.2", "mmol/L", "3.5 - 5.1", ""), row("Calcium", "9.4", "mg/dL", "8.6 - 10.2", ""),
          row("TSH", "2.1", "uIU/mL", "0.27 - 4.20", ""), row("Creatinine", "0.9", "mg/dL", "0.7 - 1.3", ""),
          row("Urea", "28", "mg/dL", "15 - 40", ""), row("SGPT (ALT)", "31", "U/L", "0 - 50", "")]
OUT = [r["test"] for r in REPORT[:9]]
MANY = REPORT + [row(n, "90", "U/L", "0 - 50", "") for n in ("SGOT (AST)", "GGT", "Alkaline Phosphatase")]


@pytest.fixture
async def chat(client, fake_llm):
    seed(name="Rahul Sharma", tests=REPORT, phone=PH)
    await flow.deliver_on_ready("RPT-P4")
    return Chat(client, PH)


def ids(buttons) -> list[str]:
    return [b[0] for b in buttons]


# --------------------------------------------------------------- bug 1 ---

async def test_bug1_no_greeting_within_two_minutes_of_a_summary(chat, fake_llm):
    first = replies(await chat.say("hii"))
    assert len(first) == 1 and "Quick summary" in first[0].text
    assert replies(await chat.say("hello")) == []
    assert replies(await chat.say("See summary", rid="summary"))
    assert replies(await chat.say("hii")) == []  # also after "See summary"
    both = replies(await chat.say("hii\nsugar kitna hai"))  # a real question is always answered, without a greeting
    assert len(both) == 1 and "8.1" in both[0].text and "How can I help" not in both[0].text
    db.col("messages").update_many({}, {"$set": {"created_at": db.utcnow().replace(year=2025)}})
    assert "Rahul" in replies(await chat.say("hii"))[0].text  # later on, a greeting is normal
    assert not fake_llm.calls


# --------------------------------------------------------------- bug 2 ---

@pytest.mark.parametrize("text", ["how many total test in it", "how many tests", "total test kitne hai", "kitne test hue",
                                  "how many are abnormal", "kitne total test hai isme", "कुल कितने टेस्ट हैं"])
async def test_bug2_count_is_answered_with_the_number(fake_llm, text):
    seed(tests=REPORT, phone=PH)
    ans = await answer_message(PH, text)
    assert ans.intent == "count_tests" and "15" in ans.reply and "🟢 6" in ans.reply and "🔴 5" in ans.reply
    assert "HbA1c" not in ans.reply and not fake_llm.calls


async def test_bug2_exact_text_and_section_count(fake_llm):
    seed(tests=REPORT, phone=PH)
    ans = await answer_message(PH, "how many total test in it")
    assert ans.reply == "Your report has *15 tests*: 🟢 6 normal, 🟡 4 slightly out, 🔴 5 need attention."
    assert "*3 sugar tests*" in (await answer_message(PH, "how many tests for sugar")).reply


# --------------------------------------------------------------- bug 3 ---

async def test_bug3_summary_is_grouped_complete_and_counts_are_real(fake_llm):
    seed(tests=REPORT, phone=PH)
    ans = await answer_message(PH, "See summary", interactive_id="summary")
    assert ("9 results are outside the normal range, in Sugar (3), Vitamins (2), Iron (2) and "
            "Salts (electrolytes) (2):") in ans.reply
    for name in OUT:
        assert ans.reply.count(f"*{name}*") == 1, name
    for heading in ("_Sugar_", "_Vitamins_", "_Iron_", "_Salts (electrolytes)_"):
        assert heading in ans.reply
    assert "more" not in ans.reply and "other results" not in ans.reply


async def test_bug3_more_than_ten_shows_top_six_and_show_all(fake_llm):
    seed(tests=MANY, phone=PH)
    ans = await answer_message(PH, "See summary", interactive_id="summary")
    assert "12 results are outside" in ans.reply and ans.reply.count("\n• ") == 6
    assert ans.buttons[0] == ("out_of_range", "Show all")
    everything = await answer_message(PH, "Show all", interactive_id="out_of_range")
    assert everything.reply.count("\n• ") == 12


# --------------------------------------------------------------- bug 4 ---

async def test_bug4_buttons_only_where_they_help_and_never_repeat_the_answer(fake_llm):
    seed(tests=REPORT, phone=PH)
    for text in ("how many tests", "hba1c kitna hai", "thanks", "potassium normal hai?", "who won the cricket match"):
        ans = await answer_message(PH, text)
        assert ans.buttons == [], text
    for iid, same in (("summary", "summary"), ("out_of_range", "out_of_range"), ("all_tests", "all_tests"),
                      ("diet:diabetes", "diet")):
        ans = await answer_message(PH, "tap", interactive_id=iid)
        assert not [b for b in ids(ans.buttons) if b.partition(":")[0] == same], iid
    assert ids((await answer_message(PH, "summary")).buttons) == ["all_tests", "diet:", "talk_lab"]
    diet = await answer_message(PH, "Diet tips", interactive_id="diet:")  # the summary's button works
    assert diet.intent == "diet_lifestyle" and "sugar" in diet.reply


# --------------------------------------------------------------- bug 5 ---

async def test_bug5_unclear_message_gets_one_short_question(fake_llm):
    seed(tests=REPORT, phone=PH)
    fake_llm.router = lambda m: {"intent": "unclear", "tests": []}
    ans = await answer_message(PH, "woh wala blah")
    assert ans.intent == "clarify" and "samajh nahi paaya" in ans.reply and len(ans.buttons) <= 3
    assert len(ans.reply) < 200 and "HbA1c" not in ans.reply and not fake_llm.sent("answer")


async def test_bug5_ai_down_asks_instead_of_listing_abnormal_tests(fake_llm):
    seed(tests=REPORT, phone=PH)
    fake_llm.router = lambda m: llm_mod.LLMError("down")
    fake_llm.responder = lambda m, p: llm_mod.LLMError("down")
    ans = await answer_message(PH, "Can I travel by air next week?")
    assert ans.intent == "clarify" and "HbA1c" not in ans.reply


async def test_bug5_closest_match_found_by_the_small_model(fake_llm):
    seed(tests=REPORT, phone=PH)
    fake_llm.router = lambda m: {"intent": "get_value", "tests": ["Potassium", "Not in report"]}
    ans = await answer_message(PH, "banana wala mineral?")
    assert ans.intent == "get_value" and "4.2" in ans.reply and not fake_llm.sent("answer")


async def test_weakness_question_is_not_taken_for_a_greeting(fake_llm):
    seed(tests=REPORT, phone=PH)
    assert "greeting" not in (await answer_message(PH, "kamzori kyun hai")).intent


# ------------------------------------------------------------- AI request ---

def test_system_prompt_is_short_and_the_same_for_everyone():
    text = load_system_prompt()
    assert len(text.split()) < 300 and "{" not in text


async def test_ai_gets_only_the_relevant_tests_and_four_messages(fake_llm):
    seed(tests=REPORT, phone=PH)
    for i in range(6):
        memory.save_message(PH, "in" if i % 2 == 0 else "out", f"old {i} " + "x" * 900)
    await answer_message(PH, "vitamin d low kyu hai")
    msgs = fake_llm.sent()[0]
    user = msgs[-1]["content"]
    assert "Vitamin D 25 Hydroxy|14.2|ng/mL|30-100|L" in user and "Vitamin B12|190|" in user
    assert "HbA1c" not in user and "REPLY LANGUAGE: casual Hinglish" in user
    assert len(msgs) == 1 + 4 + 1 and all(len(m["content"]) <= 300 for m in msgs[1:-1])


async def test_request_to_claude_caches_the_prompt_and_turns_thinking_off(monkeypatch):
    sent = []

    async def create(**kw):
        sent.append(kw)
        usage = SimpleNamespace(input_tokens=400, output_tokens=90, cache_creation_input_tokens=0,
                                cache_read_input_tokens=600)
        return SimpleNamespace(usage=usage, stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text='{"reply": "ok"}')])
    real = llm_mod.AnthropicLLM()
    monkeypatch.setattr(real, "_get_client", lambda: SimpleNamespace(
        beta=SimpleNamespace(messages=SimpleNamespace(create=create))))
    turn = llm_mod.start_turn()
    msgs = [{"role": "system", "content": "S"}, {"role": "user", "content": "q"}]
    for model in ("claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"):
        await real.chat_json(msgs, purpose="answer", model=model, max_tokens=300, cache=True)
    sonnet, haiku, opus = sent
    assert sonnet["system"][0]["cache_control"] == {"type": "ephemeral"} and sonnet["max_tokens"] == 300
    assert sonnet["thinking"] == {"type": "between_tools"} and "fallbacks" not in sonnet
    assert haiku["thinking"] == {"type": "disabled"}
    assert "thinking" not in opus and opus["max_tokens"] > 300  # can't be turned off there: leave room for it
    assert turn == {"input": 3000, "output": 270, "cached": 1800, "calls": 3}


async def test_tokens_are_stored_with_the_reply(chat, fake_llm):
    def responder(m, p):
        llm_mod._log_usage(PH, p, "claude-sonnet-5-5", 800, 120)
        return {"reply": "Dhoop kam milne se vitamin D kam ho jaata hai.", "answer_source": "patient_report"}
    fake_llm.responder = responder
    await chat.say("vitamin d low kyu hai")
    last = db.col("messages").find_one({"phone": PH, "direction": "out"}, sort=[("_id", -1)])
    assert last["meta"]["tokens"] == {"input": 800, "output": 120, "cached": 0, "calls": 1}


async def test_report_date_does_not_make_an_invented_value_look_real(fake_llm):
    seed(tests=REPORT, phone=PH)
    db.col("reports").update_many({}, {"$set": {"report_date": "2026-11-13"}})
    fake_llm.responder = lambda m, p: {"reply": "Your vitamin D is 13 ng/mL.", "answer_source": "patient_report"}
    ans = await answer_message(PH, "could my tiredness come from something in this report")
    assert "13 ng" not in ans.reply


async def test_the_real_count_is_not_taken_for_an_invented_value(fake_llm):
    seed(tests=REPORT, phone=PH)
    fake_llm.responder = lambda m, p: {"reply": "Most of your 15 tests are fine.", "answer_source": "patient_report"}
    ans = await answer_message(PH, "could my tiredness come from something in this report")
    assert "15 tests" in ans.reply and len(fake_llm.sent()) == 1


# ------------------------------------------------------------ the replay ---

def estimate_tokens(text: str) -> int:
    """On the high side: about 3 characters per token for mixed English / Hinglish / numbers."""
    return len(text) // 3 + 1


async def test_replay_of_the_live_chat(chat, fake_llm):
    from app.ai.schemas import ANSWER
    why = ("*Vitamin D* kam hone ke aam kaaran: dhoop kam milna aur khane mein kami.\n\nRoz subah 15-20 minute dhoop "
           "lijiye aur doctor ko report dikhaiye.")
    fake_llm.responder = lambda m, p: {"reply": why, "answer_source": "patient_report", "escalation_reason": "none"}
    steps = [  # message, tap id, what the reply must contain, must not contain, AI allowed
        ("hii", "", ["Quick summary"], ["How can I help"], False),
        ("See summary", "summary", ["9 results are outside", *OUT], ["more"], False),
        ("how many total test in it", "", ["*15 tests*", "🟢 6", "🟡 4", "🔴 5"], ["HbA1c"], False),
        ("sugar kitna hai", "", ["8.1", "156", "238"], ["Vitamin"], False),
        ("vitamin d low kyu hai", "", ["dhoop"], ["HbA1c"], True),
        ("kya khana chahiye", "", ["vitamins", "dhoop", "sugar", "• Meetha, cold drink aur maida kam karein"], [], False),
        ("iron theek hai?", "", ["35", "low"], ["HbA1c"], False),
        ("sab normal hai?", "", ["Nahi", "🟢 6", "🔴 5"], [], False),
    ]
    used: list[int] = []
    for text, rid, want, never, ai in steps:
        before = len(fake_llm.calls)
        msgs = replies(await chat.say(text, rid=rid))
        out = "\n".join(m.text for m in msgs)
        calls = fake_llm.calls[before:]
        used.append(sum(estimate_tokens("".join(m["content"] for m in c["messages"]) + str(ANSWER)) + 150 for c in calls))
        print(f"\n> {text}   [AI tokens ~{used[-1]}]\n{out}\n  buttons: {[m.buttons for m in msgs]}")
        assert out.strip(), text
        for w in want:
            assert w in out, (text, w, out)
        for w in never:
            assert w not in out, (text, w, out)
        assert bool(calls) == ai, (text, [c["purpose"] for c in calls])
        assert "page" not in out.lower()
        assert len(out) <= settings.max_reply_chars or rid == "summary", (text, len(out))
    assert max(used) < 1500 and sum(used) / len(used) < 1500
