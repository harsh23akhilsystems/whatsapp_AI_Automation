"""Every inbound message gets exactly one reply turn, even when something inside fails."""
import pytest

from app import db
from app.ai import answer as A
from app.ai import replies as R
from app.reports import catalog as C
from tests.conftest import seed_report

PH = "919900000091"


async def _say(client, text):
    r = await client.post("/simulator/send", json={"phone": PH, "text": text})
    assert r.status_code == 200
    return r.json()["outbox"]


@pytest.mark.parametrize("failure", [RuntimeError("boom"), KeyError("missing"), TimeoutError()])
async def test_crash_inside_turn_sends_fallback(client, fake_llm, monkeypatch, failure):
    seed_report(PH)

    async def broken(*a, **kw):
        raise failure
    monkeypatch.setattr("app.ai.answer.answer_message", broken)  # where the turn worker calls it
    out = await _say(client, "mera cholestrol high h ya low")
    assert len(out) == 1 and "samajh nahi paaya" in out[0]["text"] and out[0]["ui"]["buttons"]  # Hinglish in, Hinglish out
    assert db.col("error_log").find_one({"source": "turn"})


async def test_database_down_still_replies(client, fake_llm, monkeypatch):
    seed_report(PH)

    def db_down(*a, **kw):
        raise ConnectionError("mongo down")
    monkeypatch.setattr("app.ai.answer.load_reports", db_down)
    monkeypatch.setattr("app.flow.patient_lang", db_down)
    out = await _say(client, "TSH value")
    assert out and "couldn't get that" in out[0]["text"]


async def test_empty_answer_is_never_sent(client, fake_llm, monkeypatch):
    seed_report(PH)

    async def empty(*a, **kw):
        return A.Answer("", language="en")
    monkeypatch.setattr("app.conversation.answer_message", empty)
    out = await _say(client, "hello there doctor")
    assert out and out[0]["text"].strip()


def test_status_counts_add_up_to_total():
    tests = [C.assess(t) for t in (
        {"test": "Cholesterol Total", "value": "302", "unit": "mg/dL", "reference_range": "< 200"},
        {"test": "HDL", "value": "45", "unit": "mg/dL", "reference_range": "> 40"},
        {"test": "Remarks", "value": "Reactive", "unit": "", "reference_range": ""},
        {"test": "AST:ALT Ratio", "value": "1.2", "unit": "", "reference_range": ""})]
    c = C.counts(tests)
    assert c["normal"] + c["mild"] + c["attention"] + c["unknown"] == c["total"] == 4
    text = R.ready_message({"patient_name": "A"}, tests, "en").text
    assert "⚪ 2 without a reference range" in text


def test_overview_line_is_built_from_counts():
    rows = [{"test": f"Marker {i}", "value": "5", "unit": "U/L", "reference_range": "1 - 10"} for i in range(6)]
    rows += [{"test": "Cholesterol Total", "value": "302", "unit": "mg/dL", "reference_range": "< 200"},
             {"test": "Triglycerides", "value": "531", "unit": "mg/dL", "reference_range": "< 150"},
             {"test": "TSH", "value": "13.4", "unit": "uIU/mL", "reference_range": "0.27 - 4.2"}]
    text = R.overview({"report_id": "R"}, [C.assess(r) for r in rows], "en").text
    assert "*9 tests*: 🟢 6 normal, 🔴 3 need attention" in text
    assert "3 results are outside the normal range, in Cholesterol / fats (2) and Thyroid (1):" in text  # every one listed, none hidden behind "…and N more"
    for name in ("Cholesterol Total", "Triglycerides", "TSH"):
        assert f"*{name}*" in text
    assert "look fine" not in text and "more" not in text
