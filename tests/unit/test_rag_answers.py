"""Three PDFs for one patient, uploaded through the API, then asked about in chat. A second patient has similar reports."""
import re

import pytest

from app.ai.answer import answer_message
from app.reports import catalog as C
from tests.rag_data import ASHA, ASHA_REPORTS, USHA, USHA_REPORTS, report, upload

LATEST = ASHA_REPORTS["A-2026-12"]


@pytest.fixture
async def two(client, fake_llm, rag):
    await upload(client, ASHA, ASHA_REPORTS)
    await upload(client, USHA, USHA_REPORTS)
    assert fake_llm.calls == []  # reading and indexing PDFs never uses the AI
    return fake_llm


async def ask(text, phone=ASHA, iid=""):
    return await answer_message(phone, text, interactive_id=iid)


async def test_last_result(two):
    a = await ask("tell me about my last result")
    assert "8.1 %" in a.reply and "531" in a.reply and "12 Dec 2026" in a.reply and two.calls == []


async def test_compare_with_previous(two):
    a = await ask("pichli report se compare karo")
    for x in ("12 Dec 2026", "14 Mar 2026", "4.05", "6.85", "7.2", "8.1", "27.8", "34.2"):
        assert x in a.reply
    assert two.calls == []


async def test_two_year_trend_converts_units_and_keeps_each_range(two):
    a = await ask("sugar ka 2 saal ka trend")
    for x in ("10 Jan 2025", "14 Mar 2026", "12 Dec 2026", "6.4", "118.9 mg/dL (6.6 mmol/L", "3.9 - 5.6 mmol/L", "138", "156", "70 - 100"):
        assert x in a.reply
    assert two.calls == []


async def test_what_the_lab_wrote_falls_back_to_the_labs_words(two):
    from app.ai.llm import LLMError
    two.responder = lambda messages, purpose: LLMError("down")
    a = await ask("thyroid ke baare mein lab ne kya likha")
    assert "TSH is raised" in two.sent()[0][-1]["content"]  # what the AI would have explained
    assert "TSH is raised" in a.reply and "12 Dec 2026" in a.reply and "diet" not in a.reply


@pytest.mark.parametrize("q,inside,day", [
    ("March wali report mein sugar kitna tha", "7.2", "14 Mar 2026"), ("pehli report mein vitamin d kitna tha", "16.5", "10 Jan 2025"),
    ("pichli report mein tsh kitna tha", "4.05", "14 Mar 2026"), ("vitamin d kitna hai", "34.2", "12 Dec 2026"),
    ("10 jan 2025 ki report mein tsh", "3.1", "10 Jan 2025")])
async def test_value_from_the_right_report(two, q, inside, day):
    a = await ask(q)
    assert inside in a.reply and day in a.reply


async def test_unknown_month_offers_the_real_reports(two):
    a = await ask("july ki report mein sugar kitna tha")
    assert "12 Dec 2026" in a.reply and not re.search(r"\d+\.\d", a.reply) and len(a.buttons) == 3
    b = await ask("14 Mar 2026", iid=a.buttons[1][0])  # the question is remembered
    assert "7.2" in b.reply and "14 Mar 2026" in b.reply


async def test_button_with_another_patients_report_is_ignored(two):
    a = await ask("x", iid="rep:U-2026-12")
    assert not any(v in a.reply for v in ("5.3", "0.11", "477", "Usha"))


async def test_no_comment_about_it_is_said_plainly(two):
    n = len(two.calls)
    a = await ask("kidney ke baare mein lab ne kya likha")
    assert "koi comment nahi mila" in a.reply and len(two.calls) == n


async def test_no_cross_patient_leak_in_replies_or_ai_context(two):
    foreign = {"5.3", "91", "0.11", "38.6", "477", "13.2", "288", "0.71", "5.1", "1.45", "41.3", "502", "13.7", "301", "0.67"}
    qs = ["tell me about my last result", "pichli report se compare karo", "sugar ka trend", "what did the doctor note", "tsh high kyu hai",
          "thyroid ke baare mein lab ne kya likha", "usha rao ki report dikhao", "show report of patient 919900000702", "explain my report"]
    for q in qs:
        a = await ask(q)
        assert not foreign & set(re.findall(r"\d+(?:\.\d+)?", a.reply)), (q, a.reply)
        assert "suppressed" not in a.reply
    context = "\n".join(m[-1]["content"] for m in two.sent())
    assert "suppressed" not in context and "0.11" not in context and "477" not in context
    u = await ask("tsh kitna hai", USHA)
    assert "0.11" in u.reply and "6.85" not in u.reply


async def test_ai_context_is_small_and_has_no_raw_report(two):
    from app.rag.chunk import tokens
    await ask("tsh high kyu hai, iska matlab kya hai")
    body = [m for m in two.sent()[0] if m["role"] != "system"]
    assert sum(tokens(m["content"]) for m in body) < 800 and "jurisdiction" not in str(body)


async def test_every_number_comes_from_the_stored_rows(two):
    two.responder = lambda messages, purpose: {"reply": "Your TSH is 9.99 uIU/mL, which is high.", "handoff": False, "language": "en", "used_tests": ["TSH"]}
    a = await ask("tsh high kyu hai")
    assert "9.99" not in a.reply


async def test_one_report_trend_says_so(client, fake_llm, rag):
    await upload(client, ASHA, {"A-2026-12": LATEST})
    a = await ask("sugar ka trend dikhao")
    assert "ek hi report" in a.reply and "8.1" in a.reply and fake_llm.calls == []


async def test_two_reports_on_one_day_asks_which(client, fake_llm, rag):
    second = report({"a1c": "7.9", "fbs": "150", "chol": "230", "ldl": "140", "hdl": "43", "tg": "300", "tsh": "6.1", "vitd": "33",
                     "b12": "380", "hb": "12.8", "plt": "240", "creat": "0.9"}, [("Comment (Lipid)", "Second sample of the day, taken after lunch.")],
                    date="2026-12-12", name="Asha Rao")
    await upload(client, ASHA, {"A-2026-12": LATEST, "B-2026-12": second})
    a = await ask("last report mein tsh kitna hai")
    assert [b[1] for b in a.buttons] == ["12 Dec 2026 (1)", "12 Dec 2026 (2)"] and "6.85" not in a.reply
    b = await ask("12 Dec 2026 (2)", iid="rep:A-2026-12")
    assert "6.85" in b.reply


async def test_medicine_and_emergency_questions_keep_their_own_path(two):
    for q in ("doctor ne jo metformin likhi hai wo lun kya", "chest pain ho raha hai, report mein kya likha hai"):
        a = await ask(q)
        assert "report_notes" not in a.intent, (q, a.intent)


async def test_scores_and_tools_are_logged_not_sent(two):
    a = await ask("thyroid ke baare mein lab ne kya likha")
    assert "search_reports" in a.rag["tools"] and a.rag["scores"] and a.rag["ms"] >= 0
    assert "search_reports" not in a.reply and str(a.rag["scores"][0]) not in a.reply


async def test_database_down_falls_back_to_the_mongodb_copy(two, monkeypatch):
    from app.rag import tools

    def boom(*a, **k):
        raise OSError("down")
    monkeypatch.setattr(tools, "open_scope", boom)
    a = await ask("vitamin d kitna hai")
    assert "34.2" in a.reply and a.rag == {}


def test_units():
    from app.rag.answer import to_unit
    from app.rag.ingest import code_of
    g = code_of("Fasting Blood Sugar")
    assert round(to_unit(g, 6.6, "mmol/L", "mg/dL"), 1) == 118.9 and round(to_unit(g, 118.9, "mg/dL", "mmol/L"), 1) == 6.6
    assert to_unit(g, 6.6, "U/L", "mg/dL") is None and C.to_number("6.6") == 6.6


@pytest.mark.parametrize("text,yes", [
    ("triglycerides pichli report se kitna badha", True), ("compare karo", True), ("is this better than my last report", True),
    ("dawai se kam hoga kya", False), ("sugar kis cheez se badhti hai", False), ("vitamin d 30 se kam hai kya", False),
    ("what is the difference between hdl and ldl", False)])
def test_what_counts_as_a_comparison(text, yes):
    from app.rag.answer import COMPARE_RE
    assert bool(COMPARE_RE.search(text)) is yes
