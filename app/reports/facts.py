"""Report Facts: everything a patient may ask about one report, computed once by code.

The model never counts, sorts or finds dates itself: it gets this object (and the fast-path handlers use it
directly). Built from the assessed tests (catalog.enrich: status, severity, category, previous value) and the
report's own text (dates, referring doctor, sample type, fasting) - never guessed: a field that isn't in the
report is "" / "unknown".

    facts = get_facts(report, tests)          # cached per report version
    facts["counts"] == {"total": 15, "normal": 6, "slightly_out": 4, "needs_attention": 5, "no_range": 0}
"""
from __future__ import annotations

import re
from collections import OrderedDict
from typing import Any

from app.config import settings
from app.reports import catalog as C

VERSION = 1

SEVERITY_RANK = {"critical": 0, "moderate": 1, "mild": 2, "normal": 3, "unknown": 4}
# clinical priority of a group when several are out of range (lower = mention first)
PRIORITY = {"Diabetes": 1, "Kidney": 2, "Liver": 3, "Thyroid": 4, "Lipid": 5, "Blood count": 6, "Electrolytes": 7,
            "Iron": 8, "Vitamins": 9, "Inflammation": 10, "Hormones": 11, "Urine": 12, "Other tests": 13}
COLOR = {"normal": "green", "mild": "yellow", "moderate": "red", "critical": "red", "unknown": "grey"}
# groups whose tests measure the same thing, so "all point the same way" is a meaningful finding
GROUP_LABEL = {"Diabetes": "sugar", "Lipid": "lipid (cholesterol/fat)", "Liver": "liver", "Kidney": "kidney",
               "Thyroid": "thyroid"}
# the test a group's finding leads with when it is out of range (what doctors look at first)
KEY_TEST = {"Diabetes": r"hba1c|glycated|glycosylated", "Lipid": r"\bldl\b", "Kidney": r"creatinine",
            "Liver": r"sgpt|\balt\b", "Thyroid": r"\btsh\b"}
# known relations between two tests (both must be in the report); factual, never a diagnosis
RELATED_PAIRS: list[tuple[str, str, str]] = [
    (r"hba1c|glycated|glycosylated", r"\beag\b|estimated average glucose|mean blood glucose",
     "eAG is calculated from HbA1c, so the two always tell the same story: average sugar over ~3 months."),
    (r"fasting", r"post ?prandial|\bpp\b|\bppbs\b",
     "Fasting sugar is measured on an empty stomach, PP sugar ~2 hours after a meal; together they show how "
     "the body handles sugar."),
    (r"\bldl\b", r"total cholesterol|cholesterol total|^cholesterol$|serum cholesterol",
     "LDL is part of total cholesterol, so they usually move together."),
    (r"sgpt|\balt\b", r"sgot|\bast\b", "ALT (SGPT) and AST (SGOT) are both liver enzymes and are read together."),
    (r"urea|\bbun\b", r"creatinine", "Urea and creatinine are both kidney-filter markers and are read together."),
    (r"\btsh\b", r"\bt3\b|\bt4\b|ft3|ft4", "TSH and T3/T4 are read together to judge thyroid function."),
]

_DATE = (r"(\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ,]*\d{2,4}(?:[ ,]+\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AaPp][Mm])?)?"
         r"|\d{4}-\d{2}-\d{2}(?:[ T]\d{1,2}:\d{2})?)")
META_RE = {
    "sample_collected": re.compile(r"(?:sample\s*)?(?:collected|collection|drawn)\s*(?:on|date|date\s*&\s*time|"
                                   r"time|at)?\s*[:\-]?\s*" + _DATE, re.I),
    "reported_on": re.compile(r"report(?:ed|ing)?\s*(?:on|date|date\s*&\s*time|time)\s*[:\-]?\s*" + _DATE, re.I),
    "registered_on": re.compile(r"regist(?:ered|ration)\s*(?:on|date|date\s*&\s*time)?\s*[:\-]?\s*" + _DATE, re.I),
    "referred_by": re.compile(r"ref(?:erred)?\.?\s*(?:by|doctor|dr)\.?\s*[:\-]?\s*((?:dr\.?\s*)?[A-Za-z][A-Za-z .]{1,40}?)"
                              r"(?=\s{2,}|\s*\n|\s*(?:sample|age|sex|gender|reg|collected|report|$))", re.I),
    "sample_type": re.compile(r"(?:sample|specimen)\s*(?:type)?\s*[:\-]\s*([A-Za-z][A-Za-z ,/()+-]{1,40}?)"
                              r"(?=\s{2,}|\s*\n|$)", re.I),
    "fasting": re.compile(r"fasting\s*(?:status|state|hours|hrs)?\s*[:\-]\s*(yes|no|non[- ]?fasting|fasting|"
                          r"\d{1,2}\s*(?:hours|hrs|h))", re.I),
}

_cache: OrderedDict[tuple, dict] = OrderedDict()
_MAX = 256


def _status(t: dict) -> str:
    s = t.get("status")
    return {"high": "HIGH", "low": "LOW", "normal": "NORMAL"}.get(s or "", "NO_RANGE")


def _beyond(t: dict) -> dict | None:
    """How far outside the printed range: {"by": 56, "pct": 56, "limit": 100, "side": "upper"}."""
    v = C.to_number(t.get("value") or "")
    lo, hi = C.parse_range(t.get("reference_range") or "")
    if v is None:
        return None
    if t.get("status") == "high" and hi is not None and v > hi:
        by, limit, side = v - hi, hi, "upper"
    elif t.get("status") == "low" and lo is not None and v < lo:
        by, limit, side = lo - v, lo, "lower"
    else:
        return None
    pct = round(by / limit * 100) if limit else None
    return {"by": _n(by), "pct": pct, "limit": _n(limit), "side": side}


def _n(x: float) -> float | int:
    return int(x) if float(x).is_integer() else round(x, 2)


def _meta(report: dict) -> dict:
    text = report.get("raw_text") or ""
    found: dict[str, str] = {}
    for key, rx in META_RE.items():
        m = rx.search(text)
        if m:
            found[key] = re.sub(r"\s+", " ", m.group(1)).strip(" .,-")
    fasting = (found.get("fasting") or "").lower()
    found["fasting"] = ("no" if "non" in fasting or fasting == "no" else "yes" if fasting else "unknown")
    return found


def _finding(cat: str, bad: list[dict], all_in_group: list[dict]) -> dict:
    key = KEY_TEST.get(cat)
    lead = next((t for t in bad if key and re.search(key, t["test"], re.I)), None) or \
        sorted(bad, key=lambda t: (SEVERITY_RANK[t["severity"]], -(abs((_beyond(t) or {}).get("pct") or 0))))[0]
    dirs = {t["status"] for t in bad}
    label = GROUP_LABEL.get(cat)
    lead_txt = f"{lead['test']} {lead['value']}{'' if lead.get('unit') == '%' else ' '}{lead.get('unit', '')}".strip()
    if label and len(bad) >= 2 and len(dirs) == 1:
        d = "high" if dirs == {"high"} else "low"
        word = label.split(" (")[0]
        scope = (f"All {len(all_in_group)} {word} tests are" if len(bad) == len(all_in_group)
                 else f"{len(bad)} of {len(all_in_group)} {word} tests are")
        text = f"{scope} {d} ({lead_txt})"
        return {"group": cat, "tests": [t["test"] for t in bad], "direction": d, "lead": lead["test"], "text": text,
                "severity": lead["severity"]}
    words = {"high": "high", "low": "low"}
    sw = ("slightly " if lead["severity"] == "mild" else "") + words.get(lead["status"], lead["status"])
    text = f"{lead['test']} is {sw} ({lead['value']} {lead.get('unit', '')})".replace(" )", ")")
    return {"group": cat, "tests": [lead["test"]], "direction": lead["status"], "lead": lead["test"], "text": text,
            "severity": lead["severity"]}


def build(report: dict, tests: list[dict]) -> dict[str, Any]:
    c = C.counts(tests)
    counts = {"total": c["total"], "normal": c["normal"], "slightly_out": c["mild"],
              "needs_attention": c["attention"], "no_range": c["unknown"], "critical": c["critical"]}
    assert counts["normal"] + counts["slightly_out"] + counts["needs_attention"] + counts["no_range"] == \
        counts["total"], "report facts: counts must add up to the total"
    groups_map = C.by_category(tests)
    groups = [{"name": cat, "tests": [t["test"] for t in ts],
               "out_of_range": sum(1 for t in ts if t["severity"] in ("mild", "moderate", "critical"))}
              for cat, ts in groups_map.items()]
    bad = [t for t in tests if t["severity"] in ("mild", "moderate", "critical")]
    bad_sorted = sorted(bad, key=lambda t: (SEVERITY_RANK[t["severity"]], PRIORITY.get(t["category"], 99)))
    # findings: one per group with out-of-range results; groups ordered by worst severity, then priority
    by_group: dict[str, list[dict]] = {}
    for t in bad_sorted:
        by_group.setdefault(t["category"], []).append(t)
    order = sorted(by_group, key=lambda g: (min(SEVERITY_RANK[t["severity"]] for t in by_group[g]),
                                            PRIORITY.get(g, 99)))
    findings = [_finding(g, by_group[g], groups_map[g]) for g in order]
    related: list[dict] = []
    for g in order:
        ts = by_group[g]
        if GROUP_LABEL.get(g) and len(ts) >= 2 and len({t["status"] for t in ts}) == 1:
            related.append({"tests": [t["test"] for t in ts], "note": "all point the same way"})
    names = [t["test"] for t in tests]
    for a, b, note in RELATED_PAIRS:
        ta = next((n for n in names if re.search(a, n, re.I)), None)
        tb = next((n for n in names if re.search(b, n, re.I) and n != ta), None)
        if ta and tb:
            related.append({"tests": [ta, tb], "note": note})
    meta = _meta(report)
    from app.utils import usable_first_name
    referred = report.get("doctor_name") or meta.get("referred_by") or ""
    return {
        "version": VERSION,
        "patient": {"first_name": usable_first_name(report.get("patient_name")),
                    "age": report.get("patient_age"), "sex": report.get("patient_sex") or "",
                    "report_id": report.get("report_id", ""), "report_date": report.get("report_date") or "",
                    "sample_collected": meta.get("sample_collected", ""), "reported_on": meta.get("reported_on", ""),
                    "referred_by": referred, "sample_type": meta.get("sample_type", ""),
                    "fasting": meta.get("fasting", "unknown"),
                    "has_fasting_test": any(re.search(r"fasting|\bfbs\b", n, re.I) for n in names)},
        "lab": {"name": settings.lab_name, "phone": settings.lab_phone, "address": settings.lab_address,
                "timings": settings.lab_timings},
        "counts": counts,
        "groups": groups,
        "tests": [{"code": t.get("code") or "", "name": t["test"], "value": t.get("value"), "unit": t.get("unit", ""),
                   "range_text": (t.get("reference_range") or "").strip(), "status": _status(t),
                   "severity": COLOR.get(t["severity"], "grey"), "group": t["category"],
                   "beyond_limit": _beyond(t),
                   "previous": ({"value": t["previous"]["value"], "date": t["previous"].get("date"),
                                 "trend": t["previous"]["trend"]} if t.get("previous") else None),
                   "kb_ref": t.get("code") or ""} for t in tests],
        "out_of_range_sorted": [t["test"] for t in bad_sorted],
        "most_important_findings": [f["text"] for f in findings],
        "findings": findings,
        "related_findings": related,
    }


def get_facts(report: dict, tests: list[dict]) -> dict:
    """Cached per report version (same key idea as the assessed tests)."""
    ex = report.get("extraction") or {}
    key = (report.get("report_id"), len(tests), ex.get("status"), ex.get("processed_pages"),
           tuple((t["test"], t.get("value")) for t in tests), report.get("doctor_name"), VERSION)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    f = build(report, tests)
    _cache[key] = f
    if len(_cache) > _MAX:
        _cache.popitem(last=False)
    return f


def numbers(facts: dict) -> set[str]:
    """Every number the facts contain (counts, values, ranges, distances): allowed in an AI reply."""
    import json

    from app.ai import guardrails as G
    return G.numbers_in(json.dumps(facts, ensure_ascii=False))
