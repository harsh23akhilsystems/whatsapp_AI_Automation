from datetime import date

import pytest

from app.rag.timewords import parse, pick

D = [date(2026, 12, 12), date(2026, 3, 14), date(2025, 3, 2), date(2025, 1, 10)]


@pytest.mark.parametrize("text,want", [
    ("tell me about my last result", [0]), ("latest report", [0]), ("aakhri report", [0]), ("pichli report", [1]), ("previous report", [1]),
    ("पिछली रिपोर्ट", [1]), ("March wali report", [1]), ("march 2025 report", [2]), ("मार्च की रिपोर्ट", [1]), ("pehli report", [3]),
    ("sabse purani report", [3]), ("my first report", [3]), ("10 jan ki report", [3]), ("14/03/2026", [1]), ("2025 ki report", [2, 3]),
    ("july ki report", []), ("may ki report", [])])
def test_which_report(text, want):
    ref = parse(text)
    assert ref is not None and pick(ref, D) == want


@pytest.mark.parametrize("text", [
    "may i know my sugar", "mai kya khau", "what should i do first", "pichle hafte se bukhar hai", "mera beta 2 saal ka hai",
    "3 mahine baad test karana hai kya", "repeat after 3 months?", "sugar pehle se kam hai", "i am 45 years old", "iron theek hai"])
def test_ordinary_words_are_not_dates(text):
    assert parse(text) is None


@pytest.mark.parametrize("text,months", [("sugar pichle 2 saal", 24), ("do saal ka trend", 24), ("last 6 months", 6), ("पिछले दो साल", 24)])
def test_spans(text, months):
    ref = parse(text)
    assert ref is not None and (ref.kind, ref.months) == ("span", months)


def test_same_day_reports_all_match():
    assert pick(parse("last report"), [D[0], D[0], D[1]]) == [0, 1]
