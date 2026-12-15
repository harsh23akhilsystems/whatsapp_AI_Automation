"""Code-level guardrails applied to every AI reply (the prompt alone is not trusted).

- hallucination check: lab-value-like numbers in the reply must exist in the report
- medicine / dosage blocking (keyword + regex; LLM self-check lives in answer.py)
- emergency + human-handoff detection
- language detection
- WhatsApp formatting cleanup and sentence-boundary truncation
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

DISCLAIMER = "ℹ️ This is for information only, not medical advice. Please consult your doctor."
DISCLAIMERS = {  # shown at most once a day, in the patient's language
    "en": DISCLAIMER,
    "hi": "ℹ️ यह जानकारी केवल समझने के लिए है, चिकित्सा सलाह नहीं। कृपया अपने डॉक्टर से सलाह लें।",
    "hinglish": "ℹ️ Yeh jaankari sirf samajhne ke liye hai, medical advice nahi. Please apne doctor se salah lein.",
}

# ---------------------------------------------------------------- numbers ---

_DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
# a number not glued to a preceding letter (so HbA1c, T3, B12 are ignored)
_NUM_RE = re.compile(r"(?<![A-Za-z\d.])\d[\d,]*(?:\.\d+)?")
_LAB_UNIT_RE = re.compile(
    r"^\s*(%|mg|g/|gm|ng|pg|ug|µg|mcg|uiu|µiu|miu|iu|mmol|meq|u/l|cells|/cumm|cumm|/ul|/µl|fl\b|"
    r"lakh|million|thousand|x\s*10|10\^|mm/hr|ratio)", re.I)
_NON_LAB_RE = re.compile(
    r"^\s*(-\s*\d+\s*)?(minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|yrs?|glass(es)?|litres?|liters?|"
    r"l\b|steps?|km|times?|servings?|cups?|meals?|am\b|pm\b|baje|ghante|din|mahine|saal|गिलास|मिनट|घंटे|दिन|महीने|साल|"
    r"jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|जनवरी|फ़रवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|"
    r"नवंबर|दिसंबर)",
    re.I)
ALWAYS_ALLOWED = {"112", "108", "102", "24", "7"}


def canon(num: str) -> str:
    s = num.replace(",", "")
    try:
        d = Decimal(s)
    except InvalidOperation:
        return s
    d = d.normalize()
    out = format(d, "f")
    return out


def numbers_in(text: str) -> set[str]:
    text = (text or "").translate(_DEVANAGARI_DIGITS)
    return {canon(m.group()) for m in _NUM_RE.finditer(text)}


def lab_like_numbers(reply: str) -> list[str]:
    """Numbers in the reply that look like lab values (not '30 minutes', not list numbering)."""
    reply = (reply or "").translate(_DEVANAGARI_DIGITS)
    out = []
    for m in _NUM_RE.finditer(reply):
        raw = m.group()
        after = reply[m.end():m.end() + 14]
        c = canon(raw)
        if _NON_LAB_RE.match(after):
            continue
        has_unit = bool(_LAB_UNIT_RE.match(after))
        is_decimal = "." in raw
        try:
            big = Decimal(c) > 10
        except InvalidOperation:
            big = False
        if has_unit or is_decimal or big:
            out.append(c)
    return out


def ungrounded_numbers(reply: str, allowed: set[str]) -> list[str]:
    allowed = allowed | ALWAYS_ALLOWED
    return sorted({n for n in lab_like_numbers(reply) if n not in allowed})


# --------------------------------------------------------------- medicine ---

DRUG_NAMES = [
    "metformin", "glimepiride", "gliclazide", "glipizide", "sitagliptin", "vildagliptin", "teneligliptin",
    "dapagliflozin", "empagliflozin", "pioglitazone", "insulin glargine", "atorvastatin", "rosuvastatin",
    "simvastatin", "statin", "fenofibrate", "ezetimibe", "levothyroxine", "thyroxine tablet", "eltroxin",
    "thyronorm", "carbimazole", "methimazole", "ferrous", "iron tablet", "iron supplement", "folic acid",
    "paracetamol", "ibuprofen", "aspirin", "dolo", "crocin", "telmisartan", "amlodipine", "losartan",
    "fish oil", "omega-3 capsule", "vitamin d3 sachet", "calcirol", "uprise", "multivitamin", "antibiotic",
    "मेटफॉर्मिन", "इंसुलिन",
]
_DOSE_RE = re.compile(
    r"\b\d+(?:\.\d+)?\s?(mg|mcg|µg|ug|iu|units?|ml)\b(?!\s*/)"  # 500 mg (but not 128 mg/dL)
    r"|\b(\d+|one|two|half|ek|do|aadhi)\s+(tablets?|tabs?|capsules?|caps?|goli|golis|गोली)\b"
    r"|\b(once|twice|thrice)\s+(a|per)\s+day\b.*\b(tablet|capsule|medicine|dose)"
    r"|\b(tablet|capsule|medicine|dawa|dawai)\b.*\b(once|twice|thrice|daily|roz|din mein)\b",
    re.I | re.S)
MED_TOPIC_RE = re.compile(
    r"medicine|medication|tablet|capsule|pill|drug|dose|dosage|supplement|dawa|dawai|goli|syrup|injection|"
    r"दवा|दवाई|गोली|खुराक|statin|metformin|insulin", re.I)


def medicine_violation(reply: str, report_text: str = "") -> str | None:
    low = reply.lower()
    rep = report_text.lower()
    for d in DRUG_NAMES:
        if d in low and d not in rep:
            return f"drug name '{d}'"
    m = _DOSE_RE.search(reply)
    if m:
        return f"dosage pattern '{m.group()[:40]}'"
    return None


# --------------------------------------------------------------- diagnosis ---

_CONDITIONS = (r"diabet\w*|hypothyroid\w*|hyperthyroid\w*|thyroid (?:disease|disorder|problem)|anaemi\w*|anemi\w*|"
               r"cancer|leuk\w*|tumou?r|kidney (?:disease|failure)|liver (?:disease|failure|damage)|cirrhosis|"
               r"hepatitis|fatty liver|heart disease|infection|typhoid|dengue|malaria|tuberculosis|\btb\b|"
               r"pcos|gout|prediabet\w*|hypertension")
DIAGNOSIS_RE = re.compile(
    rf"\b(?:you|u)\s+(?:have|has|are suffering from|suffer from|are diagnosed with|definitely have|have got)\s+"
    rf"(?:a\s+|an\s+)?(?:{_CONDITIONS})|\byou(?:'re| are)\s+(?:a\s+)?(?:diabetic|anaemic|anemic|hypothyroid)\b|"
    rf"\b(?:aapko|apko|tumhe|tumko)\s+(?:{_CONDITIONS})\s+(?:hai|ho gaya|ho gayi|hua hai)|"
    r"आपको\s+(?:डायबिटीज़?|मधुमेह|कैंसर|थायराइड की बीमारी|एनीमिया|खून की कमी|पीलिया|टीबी)\s+(?:है|हो गया|हो गई)",
    re.I)


def diagnosis_claim(reply: str) -> str | None:
    """The AI states that the patient HAS a condition (a diagnosis). Explaining what a value can be linked to,
    or that a doctor should check for something, is fine."""
    m = DIAGNOSIS_RE.search(reply or "")
    return m.group(0)[:60] if m else None


# ------------------------------------------------------- emergency/handoff ---

EMERGENCY_RE = re.compile(
    r"chest pain|chest me dard|seene (me|mein) dard|सीने में दर्द|heart attack|can'?t breathe|cannot breathe|"
    r"saans nahi|सांस नहीं|unconscious|fainted|fainting|behosh|बेहोश|severe bleeding|bleeding heavily|"
    r"khoon beh|stroke|suicid|kill myself|end my life|want to die|marna chahta|marna chahti|आत्महत्या|"
    r"मरना चाहता|मरना चाहती",
    re.I)
HUMAN_RE = re.compile(
    r"\b(real|actual)\s+(person|human)|\btalk to (a |an )?(human|person|someone|agent|doctor at the lab)|"
    r"\b(want|need) (a )?human\b|customer care|call me|speak to (a |an )?(human|person|someone)|\binsaan\b|kisi se baat|"
    r"किसी से बात|इंसान", re.I)


def is_emergency(text: str) -> bool:
    return bool(EMERGENCY_RE.search(text or ""))


def wants_human(text: str) -> bool:
    return bool(HUMAN_RE.search(text or ""))


# --------------------------------------------------------------- language ---

_HINGLISH_WORDS = {"hai", "kya", "mera", "meri", "mere", "thik", "theek", "nahi", "nahin", "kaise", "batao",
                   "bataiye", "kitna", "kitni", "hoga", "karna", "chahiye", "kuch", "aur", "mujhe", "mujhko",
                   "bhai", "sahi", "kyu", "kyun", "acha", "accha", "haan", "ji", "dekho", "wala", "wali", "abhi",
                   "aap", "aapka", "aapki", "aapke", "aapko", "jo", "se", "ko", "ka", "ki", "ke", "mein", "hain",
                   "zyada", "jyada", "kam", "thoda", "bahut", "karein", "kariye", "karo", "lekin", "yeh", "ye",
                   "woh", "hoti", "hota", "liye", "sakte", "sakta", "rakhein", "apne", "apna", "lagta", "matlab",
                   "sabhi", "upar", "neeche", "kripya", "ghabraiye", "dikhayein", "jaldi", "batayenge", "jab", "tak",
                   "baat", "seedha", "jawab", "milein", "aapse", "chinta", "kijiye"}


_ENGLISH_MARKERS = {"what", "why", "how", "is", "are", "my", "me", "i", "the", "this", "that", "does", "do", "can",
                    "should", "will", "it", "explain", "tell", "mean", "means", "which", "when", "where", "was",
                    "and", "or", "of", "in", "about", "please", "you", "your", "have", "has", "need", "low", "high",
                    "results", "result", "value", "level", "levels"}


def is_language_ambiguous(text: str) -> bool:
    """True for messages that carry no language signal: "ok", "👍", "HbA1c?", "thanks", numbers."""
    t = text or ""
    if any("ऀ" <= ch <= "ॿ" for ch in t):
        return False
    words = set(re.findall(r"[a-z]+", t.lower()))
    return not (words & _HINGLISH_WORDS) and not (words & _ENGLISH_MARKERS)


def resolve_language(text: str, previous_texts: list[str] | None = None) -> str:
    """Language of the LATEST message. Only when it carries no signal, continue with the language of the
    most recent earlier message that did (newest first); never locked to the first message."""
    if not is_language_ambiguous(text):
        return detect_language(text)
    for prev in previous_texts or []:
        if prev and not is_language_ambiguous(prev):
            return detect_language(prev)
    return "en"


def reply_language_ok(reply: str, lang: str) -> bool:
    """Is the reply in the required language/script? Test names and units in English are fine."""
    got = detect_language(reply)
    if lang == "hi":
        return got == "hi"
    if lang == "hinglish":
        return got == "hinglish"
    return got == "en"


MED_REQUEST_RE = re.compile(  # the PATIENT asks for medicine / dose / treatment decision
    r"\b(which|what|kaun ?si|konsi|kaunsi)\b.{0,30}\b(medicine|medication|tablet|pill|drug|dawa|dawai|goli|syrup|"
    r"supplement)s?\b|\b(should|can|do) i (take|start|stop|need)\b.{0,40}\b(medicine|medication|tablet|pill|drug|"
    r"supplement|insulin|dose|treatment)s?\b|\bdose\b|\bdosage\b|dawa (le|lena|leni|lu|loon|khani)|dawai (le|lena|leni)|"
    r"goli (le|lena|leni|khani)|kitni goli|need (any )?(medicine|medication|treatment)|"
    r"दवा (लूँ|लूं|लेनी|लेना|ले)|दवाई (लूँ|लेनी|लेना)|कौन सी दवा|खुराक", re.I | re.S)


def asks_for_medicine(text: str) -> bool:
    return bool(MED_REQUEST_RE.search(text or ""))


def detect_language(text: str) -> str:
    t = text or ""
    dev = sum(1 for ch in t if "ऀ" <= ch <= "ॿ")
    letters = sum(1 for ch in t if ch.isalpha())
    if letters and dev / letters > 0.3:
        return "hi"
    words = set(re.findall(r"[a-z]+", t.lower()))
    hits = len(words & _HINGLISH_WORDS)
    # short messages: ratio test; longer replies mix in many English medical words, so a few
    # distinctly Hindi words (Roman script) are enough
    if hits >= 3 or (hits >= 1 and len(words) <= 40 and hits / max(len(words), 1) >= 0.12):
        return "hinglish"
    return "en"


# ------------------------------------------------------------- formatting ---

def whatsapp_format(text: str) -> str:
    lines = []
    for line in (text or "").replace("\r", "").split("\n"):
        s = line.strip()
        if s.startswith("|") and s.endswith("|"):
            if set(s) <= set("|-: "):
                continue  # markdown table separator
            s = " - ".join(c.strip() for c in s.strip("|").split("|") if c.strip())
        s = re.sub(r"^#{1,6}\s*", "", s)
        s = re.sub(r"\*\*(.+?)\*\*", r"*\1*", s)  # WhatsApp bold is single *
        s = re.sub(r"__(.+?)__", r"_\1_", s)
        lines.append(s)
    out = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", out).strip()


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    idx = max(cut.rfind(c) for c in (".", "!", "?", "।", "\n"))
    if idx >= limit * 0.5:
        return cut[:idx + 1].rstrip()
    sp = cut.rfind(" ")
    return (cut[:sp] if sp > 0 else cut).rstrip() + "…"


# ------------------------------------------------------ contact claims ---
# The AI must never say it lacks the doctor's details or send the patient to look for them: the backend
# attaches the verified record. Sentences like these are removed and the doctor's details appended.
NO_CONTACT_RE = re.compile(
    r"[^.!?।\n]*(?:"
    r"(?:do(?:n'?t| not)|cannot|can'?t|unable to)\s+(?:have|access|see|share|give|provide)\b[^.!?।\n]*"
    r"(?:doctor|dr\.?|hospital|clinic)[^.!?।\n]*(?:contact|number|mobile|phone|details|address)|"
    r"(?:doctor|dr\.?)[^.!?।\n]*(?:number|contact)[^.!?।\n]*(?:prescription|appointment slip|slip|visiting card)|"
    r"doctor (?:ka|ki) (?:number|contact|details?)[^.!?।\n]*(?:nahi|nahin)|"
    r"डॉक्टर[^.!?।\n]*(?:नंबर|संपर्क|जानकारी)[^.!?।\n]*नहीं|"
    r"(?:the |our )?lab(?:oratory)? team (?:can|will) help you with (?:that|this)"
    r")[^.!?।\n]*[.!?।]?", re.I)


def strip_no_contact_claims(text: str) -> tuple[str, bool]:
    """Remove "I don't have the doctor's number" style sentences. Returns (text, removed?)."""
    out, n = NO_CONTACT_RE.subn("", text or "")
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\n{3,}", "\n\n", out).strip()
    return out, n > 0
