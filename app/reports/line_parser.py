"""Test rows from plain report text (text layer or OCR), by rules: no AI, so no page ever leaves the server.

A row is one line: name, value, then unit / range / flag in any order ("TSH  6.85 H uIU/mL 0.27 - 4.20").
A line is kept only if something besides the number proves it is a result: a range, or a known unit on a known
test name. Anything else is left out rather than guessed."""
from __future__ import annotations

import re

from app.reports.extract import compute_flag

_N = r"\d+(?:,\d{2,3})*(?:\.\d+)?"
_RANGE = (rf"(?:{_N}\s*(?:-|–|—|~|to)\s*{_N}|(?:<=|>=|<|>|≤|≥|up\s?to|less than|more than|greater than|below|above)\s*:?\s*{_N})")
_UNIT = (r"(?:%|(?:m|µ|μ|u|n|p|f)?(?:g|mol|IU|U|Eq|L)\s?/\s?(?:d|m|µ|u)?L|(?:m|µ|u)?IU/m?L|mEq/L|g/dL|gm/dL|gm%|mg%|fL|pg|"
         r"(?:cells|million|millions|lakhs?|thousand|10\S{0,4}\s?\d?)\s?/\s?(?:cu\.?\s?mm|cumm|mm3|[uµμ]L|mcL|L)|"
         r"[x×]\s?10\S{0,3}\s?/\s?\S{1,4}|mm\s?/\s?(?:1st\s)?hr?|mm/hour|ratio|seconds?|secs?|index|"
         r"mL/min(?:/1\.73\s?(?:m2|m²|sq\.?m))?|/hpf|mcg/dL|Units?/L|lakh/uL|[A-Za-zµμ][\w.µμ^]{0,7}/[\w.µμ^]{1,12})")
# some labs print the previous value next to the current one: "Sodium 138.70 136.90 - mEq/L 136 - 146"
_PREV = rf"(?:(?:{_N}|\S{{1,4}}[)\]])\s+[-–—=]+\s+(?:[-–—=]+\s+)?)?"
_FLAG = r"(?:\[?\(?(?:High|Low|Normal|H|L|N|HH|LL|\*{1,2}|↑|↓)\)?\]?)"
_REST = [re.compile(p, re.I) for p in (
    rf"^\s*{_PREV}{_FLAG}?\s*(?P<unit>{_UNIT})?\s*{_FLAG}?\s*[\[(]?\s*(?P<ref>{_RANGE})\s*[\])]?\s*(?P<unit2>{_UNIT})?\s*{_FLAG}?\s*(?P<tail>.*)$",
    rf"^\s*{_PREV}{_FLAG}?\s*(?P<unit>{_UNIT})(?=\s|$)\s*{_FLAG}?\s*(?P<tail>.*)$")]
_VALUE = re.compile(rf"(?<![\w.,/:-])(?P<cmp>[<>]\s?)?(?P<num>{_N})(?=\s|$|[HL*]\b|%)")
_WORDS = r"(?:non[- ]?reactive|reactive|not detected|detected|negative|positive|nil|absent|present|traces?|1:\d+)"
_QUALITATIVE = re.compile(rf"^(?P<name>.{{2,60}}?)\s+(?P<value>{_WORDS}|\d?\+{{1,4}})(?:\s+(?P<ref>(?:<\s?)?{_WORDS}))?\s*$", re.I)
_QUALITATIVE_TEST = re.compile(r"urine|ketone|nitrite|protein|glucose|sugar|bilirubin|blood|leu[ck]ocyte|widal|typhi|hbsag|hiv|hcv|vdrl|"
                               r"dengue|malaria|\bns1\b|crp|\baso\b|\bra\b|bacteria|cast|crystal|yeast|mucus", re.I)
_NOT_A_TEST = re.compile(r"\b(page|age|date|phone|mobile|sample id|report id|patient|ref(?:erred)? by|reg(?:istration)?|barcode|"
                         r"collected|received|address|pin|www|email|desirable|borderline|optimal|near optimal|deficien\w+|"
                         r"insufficien\w+|sufficien\w+|toxicity|trimester|pre-?diabet\w+|non-?diabet\w+|adults?|children|"
                         r"years?|months?|very high|high risk|low risk|moderate|target|goal|therapeutic|normal range)\b|:\s*$", re.I)
_METHOD = re.compile(r"\s*[\[(]?\b(method|calculated|derived|spectrophotometry|photometry|clia|eclia|elisa|hplc|ise|immunoturbidimetry)\b.*$",
                     re.I)


def _clean_name(s: str) -> str:
    s = re.sub(r"^[^A-Za-z0-9]+|^\d+[.)]\s+", "", s)
    s = re.sub(r"[\s:;.,|*=_~'\"-]+$", "", s)
    return re.sub(r"\s+", " ", s)[:120]


def parse_line(line: str) -> dict | None:
    from app.knowledge.kb_repository import get_kb
    line = re.sub(r"[|¦]+", " ", line).strip()
    if len(line) < 5 or len(line) > 220:
        return None
    for m in _VALUE.finditer(line):
        name = _clean_name(_METHOD.sub("", line[:m.start()]))
        if not re.search(r"[A-Za-z]{2}", name) or len(name.split()) > 9:
            continue
        if _NOT_A_TEST.search(name):
            return None
        rest = line[m.end():]
        for rx in _REST:
            r = rx.match(rest)
            if not r:
                continue
            g = r.groupdict()
            ref = re.sub(r"\s+", " ", g.get("ref") or "").replace("—", "-").replace("~", "-")
            unit = (g.get("unit") or g.get("unit2") or "").strip()
            if not ref and get_kb().code_for(name) is None:
                continue
            if len((g.get("tail") or "").split()) > 8:  # a sentence that happens to contain a number
                continue
            value = ((m.group("cmp") or "") + m.group("num")).replace(" ", "")
            return {"test": name, "section": "", "value": value, "unit": unit, "reference_range": ref,
                    "flag": compute_flag(value, ref) or "unknown"}
    q = _QUALITATIVE.match(line)
    if q and len(q["name"].split()) <= 6 and not _NOT_A_TEST.search(q["name"]) and _QUALITATIVE_TEST.search(q["name"]):
        return {"test": _clean_name(q["name"]), "section": "", "value": q["value"], "unit": "",
                "reference_range": q["ref"] or "", "flag": "unknown"}
    return None


def ocr_plausible(t: dict) -> dict | None:
    """OCR can lose a decimal point ("443" for 4.43, "20-35" for 2.0-3.5). A value ten times off its range is
    dropped, and a range that cannot be right is removed, rather than telling a patient a wrong result."""
    from app.reports.catalog import parse_range, to_number
    v, (lo, hi) = to_number(t["value"]), parse_range(t["reference_range"])
    if re.search(r"(?<![\d.])0\d", t["value"]):
        return None
    lost_in_range = bool(re.search(r"(?<![\d.])0\d", t["reference_range"]))
    if v is None or (lo is None and hi is None):
        return {**t, "reference_range": "", "flag": "unknown"} if lost_in_range else t
    value_dot, range_dot = "." in t["value"], "." in t["reference_range"]
    if range_dot and not value_dot and hi and v > 8 * hi:
        return None
    if not value_dot and v >= 100 and hi and v > hi and v / 10 <= hi and v / 10 >= max(lo or 0, 0.3 * hi):
        return None  # "291" for AST < 35 is most likely 29.1: the scan cannot settle it
    if lost_in_range or (lo is not None and hi is not None and lo >= hi) or (
            value_dot and not range_dot and lo and v < lo / 4):
        return {**t, "reference_range": "", "flag": "unknown"}
    return t


def is_row(line: str) -> bool:
    return parse_line(line) is not None


def parse_text(text: str) -> list[dict]:
    from app.knowledge.kb_repository import get_kb
    lines = (text or "").splitlines()
    out = []
    for i, line in enumerate(lines):
        t = parse_line(line)
        if not t:
            continue
        nxt = _clean_name(lines[i + 1]) if i + 1 < len(lines) else ""
        # a long name continues on the next line: "Free Thyroxine (T4 0.90 ..." / "Free)"
        if nxt and len(nxt) <= 40 and parse_line(lines[i + 1]) is None and not re.search(r"\d{3}|\s-\s\d", nxt):
            joined = f"{t['test']} {lines[i + 1].strip()}"[:120]
            if t["test"].count("(") > t["test"].count(")") and ")" in lines[i + 1]:
                t["test"] = _clean_name(joined)
            elif get_kb().code_for(t["test"]) is None and get_kb().code_for(joined):
                t["test"] = _clean_name(joined)
        out.append(t)
    return out


def merge_ocr_passes(first: list[dict], second: list[dict]) -> list[dict]:
    """The same page read twice at different sizes. A decimal point can get lost but is not invented, so "22.7"
    beats "227"; any other disagreement means neither reading can be trusted, and the row is left out."""
    from app.knowledge.kb_repository import get_kb

    def key(t: dict) -> tuple:
        return (get_kb().code_for(t["test"]) or re.sub(r"[^a-z0-9]", "", t["test"].lower()), t["unit"].lower()[:3])

    other: dict[tuple, list[dict]] = {}
    for t in second:
        other.setdefault(key(t), []).append(t)
    out = []
    for t in first:
        twins = other.pop(key(t), [])
        if not twins:
            out.append(t)
            continue
        same = next((x for x in twins if x["value"] == t["value"]), None)
        if same:
            out.append(t if t["reference_range"] or not same["reference_range"] else same)
            continue
        dotted = [x for x in (t, *twins) if "." in x["value"]]
        if len(dotted) == 1 and all(x["value"].replace(".", "") == t["value"].replace(".", "") for x in twins):
            out.append(dotted[0])
    out += [t for ts in other.values() for t in ts]
    return [t for t in (ocr_plausible(x) for x in out) if t]
