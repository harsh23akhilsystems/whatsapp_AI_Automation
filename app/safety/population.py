"""Children and pregnancy: reference ranges differ, so the patient is told (once per report) that the range
printed on the report is the one that applies and to go through it with the right doctor."""
from __future__ import annotations

import re

from app import db

_AGE_RE = re.compile(r"\bage\b[^:\n]{0,15}[:\-]\s*(\d{1,3}(?:\.\d+)?)\s*(y(?:rs?|ears?)?|m(?:onths?|ths?)?|d(?:ays?)?)?",
                     re.I)
_SEX_RE = re.compile(r"\b(?:sex|gender)\b[^:\n]{0,10}[:\-]\s*(?:\d{1,3}\s*\w*\s*/\s*)?(male|female|m|f)\b", re.I)
_SLASH_SEX_RE = re.compile(r"\bage\s*/\s*(?:sex|gender)\s*[:\-]\s*\d{1,3}\s*\w*\s*/\s*(male|female|m|f)\b", re.I)
PREGNANCY_RE = re.compile(r"pregnan|garbh|गर्भ|expecting a baby|antenatal|\bANC\b|trimester|प्रेग्नें", re.I)


def profile(report: dict) -> dict:
    """{'age_years': float|None, 'sex': 'male'|'female'|None, 'pregnant': bool} from fields or report text."""
    text = report.get("raw_text") or ""
    age = report.get("patient_age")
    if age is None:
        m = _AGE_RE.search(text[:3000])
        if m:
            n, unit = float(m.group(1)), (m.group(2) or "y").lower()
            age = n / 12 if unit.startswith("m") else n / 365 if unit.startswith("d") else n
    sex = (report.get("patient_sex") or "").lower() or None
    if not sex:
        m = _SLASH_SEX_RE.search(text[:3000]) or _SEX_RE.search(text[:3000])
        if m:
            sex = "female" if m.group(1).lower().startswith("f") else "male"
    return {"age_years": float(age) if age is not None else None, "sex": sex,
            "pregnant": bool(PREGNANCY_RE.search(text[:5000]))}


def _t(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


def note(report: dict, question: str, lang: str) -> tuple[str, str]:
    """(kind, text) or ("", "")."""
    p = profile(report)
    if p["age_years"] is not None and p["age_years"] < 18:
        return "child", _t(lang,
                           "👶 This is a child's report. Normal ranges for children change with age, so the range "
                           "printed on the report is the one that applies. Please go through the results with the "
                           "child's paediatrician.",
                           "👶 यह एक बच्चे की रिपोर्ट है। बच्चों की नॉर्मल रेंज उम्र के साथ बदलती है, इसलिए रिपोर्ट पर छपी "
                           "रेंज ही मानें। नतीजे बच्चे के डॉक्टर (पीडियाट्रिशियन) के साथ ज़रूर देखें।",
                           "👶 Ye ek bachche ki report hai. Bachchon ki normal range umar ke saath badalti hai, isliye "
                           "report par chhapi range hi maniye. Results bachche ke doctor (paediatrician) ke saath "
                           "zaroor dekhiye.")
    if (p["sex"] != "male") and (p["pregnant"] or PREGNANCY_RE.search(question or "")):
        return "pregnancy", _t(lang,
                               "🤰 Some normal ranges are different during pregnancy, so please go through these "
                               "results with your gynaecologist or doctor.",
                               "🤰 गर्भावस्था में कुछ नॉर्मल रेंज अलग होती हैं, इसलिए ये नतीजे अपनी गायनेकोलॉजिस्ट या डॉक्टर के "
                               "साथ ज़रूर देखें।",
                               "🤰 Pregnancy mein kuch normal ranges alag hoti hain, isliye ye results apni "
                               "gynaecologist ya doctor ke saath zaroor dekhiye.")
    return "", ""


def already_shown(phone: str, report_id: str, kind: str) -> bool:
    return db.col("messages").find_one({"phone": phone, "direction": "out", "meta.population_note": f"{report_id}:{kind}"},
                                       {"_id": 1}) is not None
