"""Intent router: which messages are answered by code (instant, free) and which go to the LLM.

Order: emergency > talk_to_human > button/list taps > short command-like phrases > tests the patient
names (-> explain_test via LLM) > everything else (-> LLM: general/compare/off-topic).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.ai import guardrails as G

INTENTS = ("emergency", "talk_to_human", "greeting", "thanks", "get_report", "summary", "out_of_range", "list_tests", "category",
           "explain_test", "lab_services", "llm")


@dataclass
class Route:
    intent: str
    arg: str = ""


_SUMMARY = re.compile(
    r"^(see )?summary$|^(what|wat|wht)( i|')?s (this|that)\b|^what is (this|that)( report)?$|"
    r"^(ye|yeh|ya|kya) (kya|hai)( hai)?\b|^kya hai (ye|yeh)|^(ye|yeh) (report )?kya hai|"
    r"^(explain|summari[sz]e) (my |the )?report|^(meri |my )?report (explain|samjhao|samjha do|batao|bata do|"
    r"summary)|^report ke baare mein|^यह क्या है|^ये क्या है|^रिपोर्ट (समझाओ|समझाइए|बताओ)|^सारांश|"
    r"^summary dekhein$|^सारांश देखें$", re.I)
_OUT = re.compile(
    r"out[- ]of[- ]range|abnormal|^(which|what) (tests? )?(are|is) (high|low|bad|not normal)|"
    r"high (or|and|ya|aur) low|kya gadbad|kuch gadbad|kharab|kaun se (test )?(high|low|kharab)|range se bahar|"
    r"सीमा से बाहर|कौन (से|सा) .*(ज़्यादा|ज्यादा|कम|खराब)", re.I)
_LIST = re.compile(
    r"\b(list|show)\b.*\btests?\b|^all (the |my )?tests?$|(saare|sare|sabhi|sab) tests?|^see all tests$|"
    r"kaun kaun se test|which tests (were|are) (done|there)|सभी टेस्ट|सारे टेस्ट|कौन कौन से टेस्ट|^saare tests$", re.I)
_LAB = re.compile(
    r"\b(timings?|opening|closing|open|close|working hours)\b|home collection|ghar se sample|sample (lene|collect)|"
    r"\bbook(ing)?\b|\bprice\b|\bcost\b|\brate\b|\bcharges?\b|\baddress\b|kahan hai|kitne baje|location|"
    r"घर से सैंपल|बुकिंग|पता|कितने बजे|समय", re.I)
_GREET = re.compile(
    r"^(hi+|hello+|hey+|hii+|namaste|namaskar|good (morning|afternoon|evening)|नमस्ते|हेलो|हाय)( there| ji| sir| mam)?$", re.I)
_THANKS = re.compile(r"^(ok(ay)?|k|thanks?( you)?|thank u|thx|ty|dhanyavaad|shukriya|great|nice|done|theek hai|"
                     r"thik hai|achha|accha|👍|🙏|धन्यवाद|ठीक है|ok thanks?|okay thanks?)$", re.I)
_GET_REPORT = re.compile(r"^(get my report|send (my )?report|report (bhejo|send karo)|meri report|मेरी रिपोर्ट)$", re.I)
_TALK = re.compile(r"^(talk to the lab|lab se baat karein|लैब से बात करें|talk_lab)$", re.I)


def route(text: str, interactive_id: str = "", tests: list[dict] | None = None) -> Route:
    t = (text or "").strip()
    low = t.lower().strip(" .!?")
    if G.is_emergency(t):
        return Route("emergency")
    iid = interactive_id or ""
    if iid == "talk_lab" or _TALK.match(low) or G.wants_human(t) or low in ("human", "agent", "talk to human"):
        return Route("talk_to_human")
    if iid in ("summary", "out_of_range", "get_report"):
        return Route(iid)
    if iid == "all_tests":
        return Route("list_tests")
    if iid.startswith("cat:"):
        return Route("category", iid[4:])
    if iid.startswith("test:"):
        return Route("explain_test", iid[5:])
    if _GREET.match(low):
        return Route("greeting")
    if _THANKS.match(low) or (t and all(not ch.isalnum() for ch in t)):  # "ok", "thanks", only emojis
        return Route("thanks")
    if _GET_REPORT.match(low):
        return Route("get_report")
    short = len(low.split()) <= 7
    if short and _SUMMARY.search(low):
        return Route("summary")
    if short and _LIST.search(low):
        return Route("list_tests")
    if short and _OUT.search(low):
        return Route("out_of_range")
    from app.reports.catalog import resolve_tests
    if tests and resolve_tests(t, tests):
        return Route("explain_test")
    if short and _LAB.search(low):
        return Route("lab_services")
    return Route("llm")
