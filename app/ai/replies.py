"""Replies built in code from the structured report (no LLM): instant, free, and always correct numbers.

Every builder returns an `Out` (one WhatsApp message): text, optional reply buttons or list.
Languages: en, hi (Devanagari), hinglish (casual Roman script). Other languages get English here
(the LLM answers free-form questions in any language).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from app.config import settings
from app.reports import catalog as C

DISCLAIMER_LINE = {
    "en": "_This explains your report; it's not a diagnosis. Your doctor will guide treatment._",
    "hi": "_यह आपकी रिपोर्ट की जानकारी है, निदान नहीं। इलाज के बारे में आपके डॉक्टर ही बताएँगे।_",
    "hinglish": "_Yeh aapki report ki jaankari hai, diagnosis nahi. Treatment ke liye aapke doctor guide karenge._",
}


@dataclass
class Out:
    text: str
    buttons: list[tuple[str, str]] = field(default_factory=list)   # (id, title)
    list_button: str = ""                                           # list message: button label
    sections: list[dict] = field(default_factory=list)              # list message sections


def _t(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


# ------------------------------------------------------------------ buttons ---

def btn(lang: str, key: str) -> tuple[str, str]:
    titles = {
        "summary": ("See summary", "सारांश देखें", "Summary dekhein"),
        "out_of_range": ("Out-of-range tests", "सीमा से बाहर टेस्ट", "Range se bahar"),
        "all_tests": ("See all tests", "सभी टेस्ट", "Saare tests"),
        "talk_lab": ("Talk to the lab", "लैब से बात करें", "Lab se baat karein"),
        "get_report": ("Get my report", "मेरी रिपोर्ट", "Meri report"),
    }[key]
    return key, _t(lang, *titles)


# ------------------------------------------------------------------ helpers ---

def first_name(name: str | None) -> str:
    """Empty when the stored name doesn't look like a real one: the greeting is then just "Hi 👋"."""
    from app.utils import usable_first_name
    return usable_first_name(name)


def nice_date(iso: str | None) -> str:
    try:
        return datetime.strptime((iso or "")[:10], "%Y-%m-%d").strftime("%-d %b")
    except ValueError:
        return iso or ""


def _range_text(t: dict) -> str:
    return (t.get("reference_range") or "").strip()


def _status_words(lang: str, t: dict) -> str:
    s, sev = t["status"], t["severity"]
    if s == "normal":
        return _t(lang, "normal", "सामान्य", "normal")
    if s == "unknown":
        return ""
    if s == "low":
        return (_t(lang, "slightly low", "थोड़ा कम", "thoda kam") if sev == "mild"
                else _t(lang, "low", "कम", "kam"))
    return (_t(lang, "slightly high", "थोड़ा ज़्यादा", "thoda zyada") if sev == "mild"
            else _t(lang, "high", "ज़्यादा", "zyada"))


def test_line(t: dict, lang: str) -> str:
    """• 🔴 *LDL Cholesterol*: 184 mg/dL (high)"""
    sw = _status_words(lang, t)
    return f"• {t['marker']} *{t['test']}*: {t['value']} {t.get('unit', '')}".rstrip() + (f" ({sw})" if sw else "")


def test_card(t: dict, lang: str) -> str:
    """The value block shown above an explanation (numbers always straight from the report)."""
    lines = [f"*{t['test']}* {t['marker']}", "",
             _t(lang, "Your value: ", "आपकी वैल्यू: ", "Aapki value: ") + f"*{t['value']} {t.get('unit', '')}*".replace(" *", "*")]
    if _range_text(t):
        rng = _range_text(t)
        if t.get("unit") and t["unit"].lower() not in rng.lower():
            rng = f"{rng} {t['unit']}"
        lines.append(_t(lang, "Normal range: ", "सामान्य सीमा: ", "Normal range: ") + rng)
    p = t.get("previous")
    if p:
        arrow = {"up": "⬆️", "down": "⬇️", "same": "➡️"}[p["trend"]]
        when = nice_date(p.get("date"))
        lines.append(_t(lang, f"Last time ({when}): ", f"पिछली बार ({when}): ", f"Pichli baar ({when}): ")
                     + f"{p['value']} → {t['value']} {arrow}")
    return "\n".join(lines)


def _plural(n: int, en1: str, enn: str) -> str:
    return en1 if n == 1 else enn


# --------------------------------------------------------------- messages ---

def ready_message(report: dict, tests: list[dict], lang: str) -> Out:
    """Sent once, right after the PDF, when the report is READY. Carries the only disclaimer."""
    c = C.counts(tests)
    name = first_name(report.get("patient_name"))
    when = nice_date(report.get("report_date"))
    hi_line = _t(lang, f"Hi {name} 👋 " if name else "Hi 👋 ", f"नमस्ते {name} 👋 " if name else "नमस्ते 👋 ",
                 f"Namaste {name} 👋 " if name else "Namaste 👋 ")
    ready = _t(lang, f"Your report{' from ' + when if when else ''} is ready.",
               f"आपकी रिपोर्ट{' (' + when + ')' if when else ''} तैयार है।",
               f"Aapki report{' (' + when + ')' if when else ''} ready hai.")
    lines = [hi_line + ready, "", _t(lang, "*Quick summary*", "*संक्षेप में*", "*Short mein*"),
             _t(lang, f"• {c['total']} tests done", f"• {c['total']} टेस्ट हुए", f"• {c['total']} tests hue"),
             _t(lang, f"• 🟢 {c['normal']} in normal range", f"• 🟢 {c['normal']} सामान्य सीमा में",
                f"• 🟢 {c['normal']} normal range mein")]
    if c["mild"]:
        lines.append(_t(lang, f"• 🟡 {c['mild']} slightly out of range", f"• 🟡 {c['mild']} सीमा से थोड़ा बाहर",
                        f"• 🟡 {c['mild']} range se thoda bahar"))
    if c["attention"]:
        lines.append(_t(lang, f"• 🔴 {c['attention']} {_plural(c['attention'], 'needs', 'need')} attention",
                        f"• 🔴 {c['attention']} पर ध्यान देना ज़रूरी", f"• 🔴 {c['attention']} par dhyan dena zaroori"))
    if c["unknown"]:  # text results, ratios without a range: counted so the lines add up to the total
        lines.append(_t(lang, f"• ⚪ {c['unknown']} without a reference range",
                        f"• ⚪ {c['unknown']} बिना रेफरेंस रेंज के", f"• ⚪ {c['unknown']} bina reference range ke"))
    if c["critical"]:
        lines += ["", _t(lang,
                         "One or more results need your doctor's attention today. Our lab team will also call you.",
                         "कुछ रिज़ल्ट पर आज ही अपने डॉक्टर से बात करें। हमारी लैब टीम भी आपको कॉल करेगी।",
                         "Kuch results ke liye aaj hi apne doctor se baat kar lijiye. Hamari lab team bhi aapko call karegi.")]
    lines += ["", _t(lang, "What would you like to see?", "आप क्या देखना चाहेंगे?", "Aap kya dekhna chahenge?"),
              "", DISCLAIMER_LINE.get(lang, DISCLAIMER_LINE["en"])]
    buttons = [btn(lang, "summary"), btn(lang, "all_tests"), btn(lang, "talk_lab")]
    return Out("\n".join(lines), buttons)


GROUP_NAMES = {"Diabetes": ("Sugar", "शुगर", "Sugar"), "Lipid": ("Cholesterol / fats", "कोलेस्ट्रॉल / फैट", "Cholesterol / fat"),
               "Liver": ("Liver", "लिवर", "Liver"), "Kidney": ("Kidney", "किडनी", "Kidney"),
               "Thyroid": ("Thyroid", "थायराइड", "Thyroid"), "Vitamins": ("Vitamins", "विटामिन", "Vitamins"),
               "Iron": ("Iron", "आयरन", "Iron"), "Electrolytes": ("Salts (electrolytes)", "नमक / इलेक्ट्रोलाइट", "Electrolytes"),
               "Blood count": ("Blood count", "खून की जाँच (CBC)", "Blood count (CBC)"),
               "Urine": ("Urine", "पेशाब", "Urine"), "Hormones": ("Hormones", "हार्मोन", "Hormones"),
               "Inflammation": ("Inflammation markers", "सूजन के मार्कर", "Inflammation markers"),
               "Other tests": ("Other tests", "अन्य टेस्ट", "Other tests")}
SEV_ORDER = {"critical": 0, "moderate": 1, "mild": 2, "normal": 3, "unknown": 4}
ALL_TESTS_INLINE_MAX = 25


def group_name(cat: str, lang: str) -> str:
    return _t(lang, *GROUP_NAMES.get(cat, (cat, cat, cat)))


def _facts(report: dict, tests: list[dict]) -> dict:
    from app.reports.facts import get_facts
    return get_facts(report, tests)


def finding_text(f: dict, lang: str, facts: dict) -> str:
    """One finding in the patient's language, built from the structured finding (no AI)."""
    if lang == "en":
        return f["text"]
    lead = next(t for t in facts["tests"] if t["name"] == f["lead"])
    val = f"{lead['name']} {lead['value']}{'' if lead['unit'] == '%' else ' '}{lead['unit']}".strip()
    grp = next(g for g in facts["groups"] if g["name"] == f["group"])
    n_all, n = len(grp["tests"]), len(f["tests"])
    high = f["direction"] == "high"
    if n >= 2:
        gname = group_name(f["group"], lang)
        if lang == "hi":
            scope = f"सभी {n_all}" if n == n_all else f"{n_all} में से {n}"
            return f"{gname} के {scope} टेस्ट {'ज़्यादा' if high else 'कम'} हैं ({val})"
        scope = f"saare {n_all}" if n == n_all else f"{n_all} mein se {n}"
        return f"{gname} ke {scope} tests {'high' if high else 'low'} hain ({val})"
    mild = f["severity"] == "mild"
    if lang == "hi":
        return f"{lead['name']} {'थोड़ा ' if mild else ''}{'ज़्यादा' if high else 'कम'} है ({lead['value']} {lead['unit']})"
    return f"{lead['name']} {'thoda ' if mild else ''}{'high' if high else 'low'} hai ({lead['value']} {lead['unit']})"


def meaning_line(facts: dict, lang: str) -> str:
    """One line on what the report means overall: built from the rule-based findings, never "looks fine"
    when results are out of range."""
    c, fs = facts["counts"], facts["findings"]
    if not fs:
        return _t(lang, "*What it means:* all your results with a normal range are within it 👍",
                  "*मतलब:* आपके सभी रिज़ल्ट सामान्य सीमा में हैं 👍", "*Matlab:* aapke saare results normal range mein hain 👍")
    main = finding_text(fs[0], lang, facts)
    also = [finding_text(f, lang, facts) for f in fs[1:3]]
    first = main[0].lower() + main[1:] if lang == "en" and not main[:2].isupper() else main
    if lang == "hi":
        line = f"*मतलब:* {c['total']} में से {c['normal']} रिज़ल्ट नॉर्मल हैं। सबसे पहले ध्यान दें: {main}।"
        return line + (f" इसके अलावा: {'; '.join(also)}।" if also else "")
    if lang == "hinglish":
        line = f"*Matlab:* {c['total']} mein se {c['normal']} results normal hain. Sabse pehle dhyan dijiye: {main}."
        return line + (f" Iske alawa: {'; '.join(also)}." if also else "")
    line = f"*What it means:* {c['normal']} of {c['total']} results are normal. The main thing to look at: {first}."
    return line + (f" Also: {'; '.join(also)}." if also else "")


def _grouped_lines(tests: list[dict], lang: str, *, only_out: bool) -> list[str]:
    """Tests grouped by section (red before yellow before green inside a group), one line each."""
    lines: list[str] = []
    for cat, ts in C.by_category(tests).items():
        ts = [t for t in ts if t["severity"] in ("mild", "moderate", "critical")] if only_out else ts
        if not ts:
            continue
        lines += [f"_{group_name(cat, lang)}_"] + [test_line(t, lang) for t in sorted(ts, key=lambda t: SEV_ORDER[t["severity"]])]
        lines.append("")
    return lines[:-1] if lines else lines


def overview(report: dict, tests: list[dict], lang: str) -> Out:
    """'See summary' / 'what is this': what the report is, ALL out-of-range results grouped (🔴 and 🟡), and
    one line on what it means. Long summaries are split into WhatsApp-sized messages by the composer."""
    f = _facts(report, tests)
    c = f["counts"]
    when = nice_date(report.get("report_date"))
    lab = settings.lab_name
    head = _t(lang, f"This is your health checkup report from {lab}{', done on ' + when if when else ''} 🧪",
              f"यह {lab} से आपकी हेल्थ चेकअप रिपोर्ट है{' (' + when + ')' if when else ''} 🧪",
              f"Yeh {lab} se aapki health checkup report hai{' (' + when + ')' if when else ''} 🧪")
    count = _t(lang, f"{c['total']} tests: 🟢 {c['normal']} normal", f"{c['total']} टेस्ट: 🟢 {c['normal']} नॉर्मल",
               f"{c['total']} tests: 🟢 {c['normal']} normal")
    if c["slightly_out"]:
        count += _t(lang, f", 🟡 {c['slightly_out']} slightly out of range", f", 🟡 {c['slightly_out']} थोड़ा बाहर",
                    f", 🟡 {c['slightly_out']} thoda bahar")
    if c["needs_attention"]:
        count += _t(lang, f", 🔴 {c['needs_attention']} need attention", f", 🔴 {c['needs_attention']} पर ध्यान ज़रूरी",
                    f", 🔴 {c['needs_attention']} par dhyan zaroori")
    if c["no_range"]:
        count += _t(lang, f", ⚪ {c['no_range']} without a range", f", ⚪ {c['no_range']} बिना रेंज",
                    f", ⚪ {c['no_range']} bina range")
    lines = [head, count + ".", "", meaning_line(f, lang)]
    if not f["out_of_range_sorted"]:
        return Out("\n".join(lines), [btn(lang, "all_tests"), btn(lang, "talk_lab")])
    n = len(f["out_of_range_sorted"])
    lines += ["", _t(lang, f"*{n} {_plural(n, 'result', 'results')} outside the normal range:*",
                     f"*{n} रिज़ल्ट सामान्य सीमा से बाहर:*", f"*{n} results normal range se bahar:*"), ""]
    lines += _grouped_lines(tests, lang, only_out=True)
    return Out("\n".join(lines), [btn(lang, "all_tests"), btn(lang, "talk_lab")])


def out_of_range(tests: list[dict], lang: str) -> Out:
    bad = [t for t in tests if t["severity"] in ("mild", "moderate", "critical")]
    if not bad:
        return Out(_t(lang, "Good news: none of your results is outside the normal range 🟢",
                      "अच्छी खबर: आपका कोई भी रिज़ल्ट सामान्य सीमा से बाहर नहीं है 🟢",
                      "Achhi khabar: aapka koi bhi result normal range se bahar nahi hai 🟢"),
                   [btn(lang, "all_tests"), btn(lang, "talk_lab")])
    lines = [_t(lang, f"*{len(bad)} {_plural(len(bad), 'result is', 'results are')} outside the normal range:*",
                f"*{len(bad)} रिज़ल्ट सामान्य सीमा से बाहर हैं:*", f"*{len(bad)} results normal range se bahar hain:*"), ""]
    lines += _grouped_lines(tests, lang, only_out=True)
    lines += ["", _t(lang, "Type any test name to know what it means.", "किसी टेस्ट का नाम लिखें, मैं समझा दूँगा।",
                     "Kisi bhi test ka naam likhiye, main samjha dunga.")]
    return Out("\n".join(lines).strip(), [btn(lang, "all_tests"), btn(lang, "talk_lab")])


def _test_rows(tests: list[dict]) -> list[dict]:
    """List-menu rows (max 10): out-of-range tests first (worst first), then the rest."""
    ordered = sorted(tests, key=lambda t: SEV_ORDER[t["severity"]])
    return [{"id": f"test:{t['test'][:150]}", "title": t["test"][:24],
             "description": f"{t['marker']} {t['value']} {t.get('unit', '')}".strip()[:72]} for t in ordered[:10]]


def all_tests_list(tests: list[dict], lang: str) -> Out:
    """'See all tests' in ONE step. Up to 25 tests: the full list as text, grouped by section with status
    emojis, then a menu to open any test. Larger reports: counts per group + the out-of-range items, and a
    menu of groups."""
    c = C.counts(tests)
    if len(tests) <= ALL_TESTS_INLINE_MAX:
        lines = [_t(lang, f"*All {c['total']} tests in your report:*", f"*आपकी रिपोर्ट के सभी {c['total']} टेस्ट:*",
                    f"*Aapki report ke saare {c['total']} tests:*"), ""]
        lines += _grouped_lines(tests, lang, only_out=False)
        lines += ["", _t(lang, "Tap below to see what a test means, or type any test name 👇",
                         "किसी टेस्ट का मतलब जानने के लिए नीचे टैप करें या उसका नाम लिखें 👇",
                         "Kisi test ka matlab jaanne ke liye neeche tap kijiye ya naam likhiye 👇")]
        return Out("\n".join(lines), list_button=_t(lang, "Explain a test", "टेस्ट समझें", "Test samjhein"),
                   sections=[{"title": _t(lang, "Tests", "टेस्ट", "Tests"), "rows": _test_rows(tests)}])
    groups = C.by_category(tests)
    lines = [_t(lang, f"*Your report has {c['total']} tests in {len(groups)} groups:*",
                f"*आपकी रिपोर्ट में {len(groups)} ग्रुप में {c['total']} टेस्ट हैं:*",
                f"*Aapki report mein {len(groups)} groups mein {c['total']} tests hain:*"), ""]
    for cat, ts in groups.items():
        g = C.counts(ts)
        bits = " ".join(x for x in (f"🟢 {g['normal']}" if g["normal"] else "", f"🟡 {g['mild']}" if g["mild"] else "",
                                    f"🔴 {g['attention']}" if g["attention"] else "",
                                    f"⚪ {g['unknown']}" if g["unknown"] else "") if x)
        lines.append(f"• *{group_name(cat, lang)}* ({len(ts)}): {bits}")
    if c["mild"] + c["attention"]:
        lines += ["", _t(lang, "*Outside the normal range:*", "*सामान्य सीमा से बाहर:*", "*Normal range se bahar:*"), ""]
        lines += _grouped_lines(tests, lang, only_out=True)
    lines += ["", _t(lang, "Tap a group to see all its tests 👇", "किसी ग्रुप के सभी टेस्ट देखने के लिए टैप करें 👇",
                     "Kisi group ke saare tests dekhne ke liye tap kijiye 👇")]
    rows = []
    for cat, ts in list(groups.items())[:10]:
        g = C.counts(ts)
        desc = " · ".join(x for x in (f"🟢 {g['normal']}" if g["normal"] else "", f"🟡 {g['mild']}" if g["mild"] else "",
                                      f"🔴 {g['attention']}" if g["attention"] else "",
                                      f"⚪ {g['unknown']}" if g["unknown"] else "") if x)
        rows.append({"id": f"cat:{cat}", "title": f"{group_name(cat, lang)} ({len(ts)})"[:24], "description": desc})
    return Out("\n".join(lines), list_button=_t(lang, "View a group", "ग्रुप देखें", "Group dekhein"),
               sections=[{"title": _t(lang, "Test groups", "टेस्ट ग्रुप", "Test groups"), "rows": rows}])


def category_tests(cat: str, tests: list[dict], lang: str) -> Out:
    ts = [t for t in tests if t["category"] == cat]
    if not ts:
        return Out(_t(lang, "I couldn't find that group in your report.", "यह ग्रुप आपकी रिपोर्ट में नहीं मिला।",
                      "Yeh group aapki report mein nahi mila."), [btn(lang, "all_tests")])
    if len(ts) <= 10:
        rows = [{"id": f"test:{t['test'][:150]}", "title": t["test"],
                 "description": f"{t['marker']} {t['value']} {t.get('unit', '')}".strip()} for t in ts]
        return Out(_t(lang, f"*{cat}*: tap a test to see what it means 👇", f"*{cat}*: टेस्ट चुनें, मैं समझा दूँगा 👇",
                      f"*{cat}*: koi test chuniye, main samjha dunga 👇"),
                   list_button=_t(lang, "View tests", "टेस्ट देखें", "Tests dekhein"),
                   sections=[{"title": cat, "rows": rows}])
    lines = [f"*{cat}*", ""] + [test_line(t, lang) for t in ts]
    lines += ["", _t(lang, "Type any test name to know what it means.", "किसी टेस्ट का नाम लिखें, मैं समझा दूँगा।",
                     "Kisi bhi test ka naam likhiye, main samjha dunga.")]
    return Out("\n".join(lines), [btn(lang, "out_of_range"), btn(lang, "talk_lab")])


def greeting(report: dict, lang: str) -> Out:
    name = first_name(report.get("patient_name"))
    hi_ = _t(lang, f"Hi {name} 👋" if name else "Hi 👋", f"नमस्ते {name} 👋" if name else "नमस्ते 👋",
             f"Namaste {name} 👋" if name else "Namaste 👋")
    return Out(hi_ + " " + _t(lang, "How can I help you with your report?", "रिपोर्ट के बारे में क्या जानना चाहेंगे?",
                              "Report ke baare mein kya jaanna chahenge?"),
               [btn(lang, "summary"), btn(lang, "out_of_range"), btn(lang, "talk_lab")])


def thanks(lang: str) -> Out:
    return Out(_t(lang, "You're welcome 🙂 Message me anytime if you have a question about your report.",
                  "आपका स्वागत है 🙂 रिपोर्ट के बारे में कोई भी सवाल हो तो कभी भी मैसेज करें।",
                  "Koi baat nahi 🙂 Report ke baare mein koi bhi sawal ho to kabhi bhi message kijiye."))


def fallback(lang: str) -> Out:
    return Out(_t(lang, "Sorry, I couldn't get that. Could you ask again in a different way?",
                  "माफ़ कीजिए, मैं समझ नहीं पाया। क्या आप दूसरे तरीके से पूछ सकते हैं?",
                  "Sorry, main samajh nahi paaya. Kya aap thoda alag tarike se pooch sakte hain?"),
               [btn(lang, "summary"), btn(lang, "out_of_range"), btn(lang, "talk_lab")])


def wait_message(lang: str) -> Out:
    return Out(_t(lang, "Give me a moment, I'm going through your report 🙂",
                  "एक मिनट, मैं आपकी रिपोर्ट देख रहा हूँ 🙂", "Ek minute, main aapki report dekh raha hoon 🙂"))


def needs_review_message(report: dict, lang: str) -> Out:
    name = first_name(report.get("patient_name"))
    who = f", {name}" if name else ""
    text = _t(lang, f"Thanks for waiting{who}. Our team is reviewing your report and will message you here shortly.",
              f"इंतज़ार के लिए धन्यवाद{who}। हमारी टीम आपकी रिपोर्ट देख रही है और जल्द ही यहाँ आपको मैसेज करेगी।",
              f"Wait karne ke liye thank you{who}. Hamari team aapki report dekh rahi hai aur jaldi hi yahan message karegi.")
    phone = lab_phone_display()
    if phone:
        text += " " + _t(lang, f"You can also call us at {phone}.", f"आप हमें {phone} पर कॉल भी कर सकते हैं।",
                         f"Aap hamein {phone} par call bhi kar sakte hain.")
    return Out(text)


def lab_phone_display() -> str:
    from app.ai.escalation import format_phone
    return format_phone(settings.lab_phone)


def lab_services(lang: str) -> Out:
    parts = []
    if settings.lab_timings:
        parts.append(_t(lang, "🕘 Timings: ", "🕘 समय: ", "🕘 Timings: ") + settings.lab_timings)
    if settings.lab_home_collection:
        parts.append(_t(lang, "🏠 Home collection: ", "🏠 घर से सैंपल: ", "🏠 Home collection: ")
                     + settings.lab_home_collection)
    if settings.lab_address:
        parts.append(_t(lang, "📍 Address: ", "📍 पता: ", "📍 Address: ") + settings.lab_address)
    if lab_phone_display():
        parts.append(_t(lang, "📞 Call: ", "📞 कॉल: ", "📞 Call: ") + lab_phone_display())
    if not parts:
        return Out(_t(lang, f"Our {settings.lab_name} team can help you with timings, home collection and bookings.",
                      f"समय, घर से सैंपल और बुकिंग के लिए हमारी {settings.lab_name} टीम आपकी मदद करेगी।",
                      f"Timings, home collection aur booking ke liye hamari {settings.lab_name} team help karegi."),
                   [btn(lang, "talk_lab")])
    return Out(f"*{settings.lab_name}*\n\n" + "\n".join(parts), [btn(lang, "talk_lab")])
