"""Which report does the patient mean? "last", "pichli", "March wali", "12 Dec", "2 saal" (English, Hinglish, Hindi)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from app.understanding.normalizer import normalize

_MONTHS = {
    1: "january|jan|janvari|जनवरी", 2: "february|feb|farvari|फरवरी|फ़रवरी", 3: "march|मार्च", 4: "april|apr|aprail|अप्रैल", 5: "may|mai|मई",
    6: "june|jun|जून", 7: "july|jul|julai|जुलाई", 8: "august|aug|agast|अगस्त", 9: "september|sept|sep|sitambar|सितंबर|सितम्बर",
    10: "october|oct|aktubar|अक्टूबर", 11: "november|nov|navambar|नवंबर|नवम्बर", 12: "december|dec|disambar|दिसंबर|दिसम्बर"}
_MONTH_OF = {w: n for n, ws in _MONTHS.items() for w in ws.split("|")}
_MONTH = "|".join(sorted(_MONTH_OF, key=len, reverse=True))
_AMBIGUOUS = {"may", "mai", "jan", "sep"}  # also ordinary words ("may I", "mai" = I): need a date word beside them
_NUM = {"ek": 1, "one": 1, "do": 2, "two": 2, "teen": 3, "three": 3, "char": 4, "chaar": 4, "four": 4, "paanch": 5, "panch": 5,
        "five": 5, "chhe": 6, "six": 6, "kuch": 2, "few": 3, "एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पाँच": 5, "पांच": 5}
_W, _E = r"(?<![\wऀ-ॿ])", r"(?![\wऀ-ॿ])"
_REPORT = r"(?:report|reports|result|results|test|tests|checkup|wala|wali|रिपोर्ट|जाँच|जांच|वाली|वाला)"

_FULL = re.compile(rf"{_W}(\d{{1,2}})(?:st|nd|rd|th)? ?(?:of )?({_MONTH})(?: (\d{{4}}))?{_E}")
_MONTH_FIRST = re.compile(rf"{_W}({_MONTH}) (\d{{1,2}})(?:st|nd|rd|th)?(?: (\d{{4}}))?{_E}")
_NUMERIC = re.compile(r"(?<!\d)(\d{1,2})[/.-](\d{1,2})[/.-](\d{2,4})(?!\d)|(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_MONTH_ONLY = re.compile(rf"{_W}({_MONTH})(?: (\d{{4}}))?{_E}")
_YEAR = re.compile(rf"{_W}(20\d\d){_E}")
_SPAN = re.compile(rf"(?<!after )(?<!every )(?<!next )(?<!har )(?<!in )(?<!agle ){_W}(?:(?:pichle|pichhle|last|past|पिछले) )?(\d{{1,2}}|{'|'.join(_NUM)}) ?(saal|sal|years?|yrs?|mahine|mahina|months?|साल|महीने){_E}(?! (?:baad|later|old|ke baad|mein? dobara|k[aei] h(?:ai|u|un|oon|o)|बाद|क[ाेी] (?:है|हूँ|हूं)){_E})")
_FIRST = re.compile(rf"{_W}(?:sabse puran[ia]|sabse pehl[ia]|pehl[ia] {_REPORT}|first {_REPORT}|oldest|सबसे पुरानी|पहली){_E}")
_PREVIOUS = re.compile(rf"{_W}(?:pichh?l[iae](?! (?:haft|din|raat|mahin|saal|kuch|week|night|\d))|previous|second last|puran[ia]|last time|earlier {_REPORT}|isse pehle|is se pehle|us se pehle|usse pehle|"
                       rf"pehle wal[ia]|old {_REPORT}|पिछली|पिछला|पिछले|पुरानी){_E}")
_LATEST = re.compile(rf"{_W}(?:latest|newest|most recent|recent|last(?! (?:week|night|month|year|few|\d))|abhi wal[ia]|nayi|naya|taa?za|new {_REPORT}|aakhri|akhri|current|aaj wal[ia]|"
                     rf"नई|नयी|ताज़ा|ताजा|आखिरी|आख़िरी){_E}")


@dataclass(frozen=True)
class TimeRef:
    kind: str                     # latest | previous | first | date | month | year | span
    day: int = 0
    month: int = 0
    year: int = 0
    months: int = 0               # span: how far back
    words: str = ""               # the matched words, so the rest of the question can be read without them


def parse(text: str) -> TimeRef | None:
    """The first rule that fits, most exact first."""
    raw = re.sub(r"\s+", " ", re.sub(r"[,?!।]", " ", (text or "").lower())).strip()
    m = _NUMERIC.search(raw)
    if m:
        d, mo, y = (int(m[6]), int(m[5]), int(m[4])) if m[4] else (int(m[1]), int(m[2]), int(m[3]))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return TimeRef("date", d, mo, y + 2000 if y < 100 else y, words=m[0])
    m = _FULL.search(raw)
    if m:
        return TimeRef("date", int(m[1]), _MONTH_OF[m[2]], int(m[3] or 0), words=m[0])
    m = _MONTH_FIRST.search(raw)
    if m and int(m[2]) <= 31 and m[1] not in _AMBIGUOUS:
        return TimeRef("date", int(m[2]), _MONTH_OF[m[1]], int(m[3] or 0), words=m[0])
    m = _SPAN.search(raw)
    if m:
        n = int(m[1]) if m[1].isdigit() else _NUM[m[1]]
        return TimeRef("span", months=n * (12 if re.match(r"sal|saal|year|yr|साल", m[2]) else 1), words=m[0])
    for m in _MONTH_ONLY.finditer(raw):
        near = raw[m.end():m.end() + 14]
        if m[1] not in _AMBIGUOUS or m[2] or re.match(rf" (?:ki |ka |ke |की |month )?{_REPORT}", near):
            return TimeRef("month", month=_MONTH_OF[m[1]], year=int(m[2] or 0), words=m[0])
    m = _YEAR.search(raw)
    if m:
        return TimeRef("year", year=int(m[1]), words=m[0])
    for kind, rx in (("first", _FIRST), ("previous", _PREVIOUS), ("latest", _LATEST)):
        m = rx.search(raw)
        if m:
            return TimeRef(kind, words=m[0])
    return None


def without(text: str, ref: TimeRef) -> str:
    """The question minus its time words: "March wali report mein sugar" -> "wali report mein sugar"."""
    return re.sub(r"\s+", " ", re.sub(re.escape(ref.words), " ", (text or "").lower(), count=1)).strip() if ref.words else text


def pick(ref: TimeRef, dates: list[date]) -> list[int]:
    """Indexes of the matching reports; `dates` is newest first. Same-day reports all match (the patient then chooses)."""
    if not dates:
        return []
    distinct = list(dict.fromkeys(dates))
    if ref.kind == "latest":
        want = {distinct[0]}
    elif ref.kind == "previous":
        want = {distinct[1]} if len(distinct) > 1 else set()
    elif ref.kind == "first":
        want = {distinct[-1]}
    else:
        hits = [d for d in distinct if (not ref.day or d.day == ref.day) and (not ref.month or d.month == ref.month)
                and (not ref.year or d.year == ref.year)]
        want = set(hits if ref.kind == "year" else hits[:1])  # "March" = the most recent March
    return [i for i, d in enumerate(dates) if d in want]


_HINDI_FILLER = re.compile(rf"{_W}(?:वाली|वाला|वाले|लिखा|लिखी|लिखे|डॉक्टर|डाक्टर|लैब|ने|की|का|के|को|में|से|पर|बारे|है|हैं|था|थी|थे|क्या|कुछ|कहा|बताया|"
                           rf"टिप्पणी|सलाह|दी|बताओ|बताइए|दिखाओ|समझाओ|रिपोर्ट|मेरी|मेरे|मेरा){_E}")


def words_left(text: str) -> list[str]:
    """The words that carry a topic, once time words and question words are gone."""
    from app.understanding.coverage import FILLER
    return [w for w in normalize(_HINDI_FILLER.sub(" ", text), roman=True).split() if w not in FILLER and len(w) > 1]
