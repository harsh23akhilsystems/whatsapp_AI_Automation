"""Small building blocks shared by handlers (phrases in en / hi / hinglish, no medical facts here)."""
from __future__ import annotations

import re

from app.domain.models import TurnContext
from app.knowledge.kb_repository import get_kb

SEVERITY_ORDER = {"critical": 0, "moderate": 1, "mild": 2, "normal": 3, "unknown": 4}


def tr(lang: str, en: str, hi: str, hinglish: str) -> str:
    return {"hi": hi, "hinglish": hinglish}.get(lang, en)


def btn(lang: str, bid: str, en: str, hi: str, hinglish: str) -> tuple[str, str]:
    return bid, tr(lang, en, hi, hinglish)[:20]


def talk_btn(lang: str) -> tuple[str, str]:
    return btn(lang, "talk_lab", "Talk to the lab", "लैब से बात करें", "Lab se baat karein")


def display(t: dict) -> str:
    kt = get_kb().test(t.get("code") or "")
    return kt.display if kt else t["test"]


def _num(x: str) -> str:
    return re.sub(r"\.0+$|(\.\d*?)0+$", r"\1", x.strip())


def range_phrase(t: dict, lang: str, with_unit: bool = False) -> str:
    rng = (t.get("reference_range") or "").strip()
    u = f" {t['unit']}" if with_unit and t.get("unit") else ""
    m = re.match(r"^(<|<=|≤|upto|up to)\s*([\d.]+)", rng, re.I)
    if m:
        v = _num(m.group(2)) + u
        return tr(lang, f"normal below {v}", f"नॉर्मल {v} से कम", f"normal {v} se kam")
    m = re.match(r"^(>|>=|≥)\s*([\d.]+)", rng)
    if m:
        v = _num(m.group(2)) + u
        return tr(lang, f"normal above {v}", f"नॉर्मल {v} से ज़्यादा", f"normal {v} se zyada")
    m = re.match(r"^([\d.]+)\s*[-–to]+\s*([\d.]+)", rng)
    if m:
        lo, hi = _num(m.group(1)), _num(m.group(2)) + u
        return tr(lang, f"normal {lo}-{hi}", f"नॉर्मल {lo}-{hi}", f"normal {lo}-{hi}")
    return tr(lang, f"normal {rng}", f"नॉर्मल {rng}", f"normal {rng}") if rng else ""


def status_word(t: dict, lang: str) -> str:
    s = t["status"]
    if s == "high":
        return tr(lang, "high", "ज़्यादा", "high")
    if s == "low":
        return tr(lang, "low", "कम", "low")
    if s == "normal":
        return tr(lang, "normal", "नॉर्मल", "normal")
    return tr(lang, "without a reference range", "बिना रेफरेंस रेंज", "bina reference range")


def value_line(t: dict, lang: str, marker: bool = False) -> str:
    rp = range_phrase(t, lang)
    unit = f" {t.get('unit')}" if t.get("unit") else ""
    mk = f"{t['marker']} " if marker else ""
    return f"• {mk}*{display(t)}:* {t['value']}{unit}" + (f" ({rp})" if rp else "")


def group_of(tests: list[dict]) -> str:
    groups = {str(t["group"]) for t in tests if t.get("group")}
    return groups.pop() if len(groups) == 1 else ""


def label(tests: list[dict], lang: str) -> str:
    g = get_kb().group(group_of(tests))
    if g and len(tests) > 1:
        return g.label.get(lang, g.label["en"])
    if len(tests) == 1 and tests[0].get("code") == "CHOL_TOTAL":
        return g.label.get(lang, "cholesterol") if g else "cholesterol"
    return display(tests[0]) if tests else ""


def worst(tests: list[dict]) -> dict | None:
    return min(tests, key=lambda t: SEVERITY_ORDER.get(t["severity"], 9)) if tests else None


def overall_status(tests: list[dict]) -> str:
    bad = [t for t in tests if t["status"] in ("high", "low")]
    if not bad:
        return "normal" if any(t["status"] == "normal" for t in tests) else "unknown"
    return worst(bad)["status"]  # type: ignore[index]


def doctor_nudge(tests: list[dict], lang: str) -> str:
    w = worst(tests)
    if not w or w["severity"] in ("normal", "unknown"):
        return ""
    if w["severity"] == "critical":
        return tr(lang, "Please speak to a doctor today about this.",
                  "कृपया इस बारे में आज ही डॉक्टर से बात करें।", "Is baare mein aaj hi doctor se baat kar lijiye.")
    if w["severity"] == "moderate":
        return tr(lang, "Please talk to your doctor soon.", "जल्द ही अपने डॉक्टर से बात कर लीजिए।",
                  "Doctor se jald baat kar lijiye.")
    return tr(lang, "Do show it to your doctor at your next visit.", "अगली विज़िट पर डॉक्टर को ज़रूर दिखाइए।",
              "Agli visit par doctor ko zaroor dikhaiye.")


def tips(tests: list[dict], lang: str) -> list[str]:
    st = overall_status(tests)
    g = get_kb().group(group_of(tests) or (tests[0].get("group", "") if tests else ""))
    if not g or st not in ("high", "low"):
        return []
    pool = g.tips_high if st == "high" else g.tips_low
    return pool.get(lang if lang in pool else "en", [])


def tips_block(tests: list[dict], lang: str) -> str:
    ts = tips(tests, lang)
    if not ts:
        return ""
    head = tr(lang, "What helps:", "क्या मदद करता है:", "Kya madad karta hai:")
    return head + "\n" + "\n".join(f"• {x}" for x in ts)


def why_btn(t: dict, lang: str) -> tuple[str, str]:
    if t["status"] == "low":
        return btn(lang, f"why:{t['test']}"[:200], "Why is it low?", "कम क्यों है?", "Low kyon hai?")
    return btn(lang, f"why:{t['test']}"[:200], "Why is it high?", "ज़्यादा क्यों है?", "High kyon hai?")


def diet_btn(group: str, lang: str) -> tuple[str, str]:
    return btn(lang, f"diet:{group}", "Diet tips", "खान-पान टिप्स", "Diet tips")


def followup_buttons(tests: list[dict], lang: str, *, diet: bool = True) -> list[tuple[str, str]]:
    """Next steps that make sense: only for out-of-range results (normal ones need none)."""
    bad = [t for t in tests if t["status"] in ("high", "low")]
    out: list[tuple[str, str]] = []
    if bad:
        out.append(why_btn(worst(bad), lang))  # type: ignore[arg-type]
        g = group_of(bad) or bad[0].get("group", "")
        if diet and g and get_kb().group(g):
            out.append(diet_btn(g, lang))
        out.append(talk_btn(lang))
    return out[:3]


def others_in_group(ctx: TurnContext, tests: list[dict]) -> list[dict]:
    g = group_of(tests)
    asked = {t["test"] for t in tests}
    return [t for t in ctx.tests if g and t.get("group") == g and t["test"] not in asked
            and t["status"] in ("high", "low")]


def names_joined(names: list[str], lang: str) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + tr(lang, " and ", " और ", " aur ") + names[-1]


def tests_of(ctx: TurnContext, names: list[str]) -> list[dict]:
    return [t for t in (ctx.test(n) for n in names) if t]
