import pytest

from app.ai import guardrails as G


def test_lab_like_numbers_ignore_lifestyle_and_test_names():
    reply = ("Your HbA1c is 6.9 % (range 4.0 - 5.6). Walk 30 minutes daily, drink 8 glasses of water. "
             "T3 and T4 are fine. 2 values are high. Call 112 if needed.")
    nums = G.lab_like_numbers(reply)
    assert "6.9" in nums and "4" in nums and "5.6" in nums
    assert "30" not in nums and "8" not in nums and "3" not in nums


def test_ungrounded_numbers():
    allowed = G.numbers_in("Hemoglobin 11.2 g/dL 13.0 - 17.0")
    assert G.ungrounded_numbers("Your hemoglobin is 11.2 g/dL (13.0 - 17.0).", allowed) == []
    assert G.ungrounded_numbers("Your hemoglobin is 11.20 g/dL", allowed) == []  # canonical compare
    assert G.ungrounded_numbers("Your vitamin D is 22.5 ng/mL", allowed) == ["22.5"]
    assert G.ungrounded_numbers("Platelets 2,45,000", G.numbers_in("245000")) == []


def test_devanagari_digits_are_checked():
    allowed = G.numbers_in("Fasting Blood Sugar 128 mg/dL")
    assert G.ungrounded_numbers("आपकी शुगर १२८ mg/dL है", allowed) == []
    assert G.ungrounded_numbers("आपकी शुगर १५० mg/dL है", allowed) == ["150"]


@pytest.mark.parametrize("reply,blocked", [
    ("Your fasting sugar is 128 mg/dL which is high.", False),
    ("Take metformin 500 mg twice a day.", True),
    ("You can take atorvastatin for cholesterol.", True),
    ("Take 1 tablet after dinner.", True),
    ("I can't suggest any medicine or dose; please ask your doctor.", False),
    ("Ek goli roz subah lijiye", True),
])
def test_medicine_violation(reply, blocked):
    assert (G.medicine_violation(reply) is not None) is blocked


@pytest.mark.parametrize("text,emergency", [
    ("I have chest pain right now", True), ("mujhe seene me dard ho raha hai", True),
    ("मुझे सीने में दर्द है", True), ("I want to kill myself", True), ("is my sugar ok?", False),
])
def test_emergency(text, emergency):
    assert G.is_emergency(text) is emergency


@pytest.mark.parametrize("text,human", [
    ("I want to talk to a real person", True), ("can someone call me", True), ("kisi se baat karni hai", True),
    ("is this normal for humans?", False), ("what is LDL", False),
])
def test_wants_human(text, human):
    assert G.wants_human(text) is human


@pytest.mark.parametrize("text,lang", [
    ("Is my sugar normal?", "en"), ("mera sugar level thik hai kya?", "hinglish"),
    ("मेरी रिपोर्ट कैसी है?", "hi"), ("Summarize my report", "en"),
])
def test_detect_language(text, lang):
    assert G.detect_language(text) == lang


def test_whatsapp_format_strips_tables_and_headers():
    md = "## Result\n| Test | Value |\n|---|---|\n| Hb | 11.2 |\n**Low** value"
    out = G.whatsapp_format(md)
    assert "|" not in out and "##" not in out and "*Low*" in out and "Hb - 11.2" in out


def test_truncate_sentence_boundary():
    text = "First sentence. " * 100
    out = G.truncate(text, 120)
    assert len(out) <= 120 and out.endswith(".")


def test_long_hinglish_reply_with_english_medical_terms():
    reply = ("Aapki report ke according sugar ke sabhi 4 results reference range se upar hain. Fasting Blood Sugar: "
             "128 mg/dL (normal: 70 - 100) - High. Kripya ye report apne doctor ko jaldi dikhayein.")
    assert G.detect_language(reply) == "hinglish"
    assert G.detect_language("Your fasting blood sugar is 128 mg/dL which is above the normal range.") == "en"
