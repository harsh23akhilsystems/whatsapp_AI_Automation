"""Deterministic report facts computed in code (never by the LLM).

For every extracted test:
  - ref_low / ref_high parsed from the printed reference range
  - status: high | low | normal | unknown  (from value vs printed range; printed flag only as fallback)
  - severity: normal | mild | moderate | critical  (+ the status marker 🟢 🟡 🔴)
  - category: Diabetes, Lipid, Liver, Kidney, Thyroid, Vitamins, CBC, ... (for lists and summaries)
  - previous: the same test's value in the patient's previous report, with its date and direction
Also: the alias map that resolves what patients type ("sugar", "thyroid", "B12", "शुगर") to tests.
"""
from __future__ import annotations

import re
from functools import lru_cache

import yaml

from app.config import BASE_DIR, settings

NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")
MARKER = {"normal": "🟢", "mild": "🟡", "moderate": "🔴", "critical": "🔴", "unknown": "⚪"}

# (category, regex on the test name) - first match wins; order matters (e.g. "Vitamin D" before generic "D")
CATEGORIES: list[tuple[str, str]] = [
    ("Diabetes", r"glucose|hba1c|glycated|glycosylated|blood sugar|\bfbs\b|\bppbs\b|\brbs\b|insulin|"
                 r"mean blood glucose|\beag\b|estimated average glucose"),
    ("Lipid", r"cholesterol|\bhdl\b|\bldl\b|\bvldl\b|triglycer|lipoprotein|chol/hdl|ldl/hdl|non[- ]?hdl"),
    ("Liver", r"sgpt|sgot|\balt\b|\bast\b|bilirubin|alkaline phosphatase|\balp\b|\bggt\b|gamma|albumin|globulin|"
              r"total protein|a/g ratio|ag ratio"),
    ("Kidney", r"creatinine|urea|\bbun\b|uric acid|egfr|\bgfr\b|cystatin|bun/creatinine"),
    ("Thyroid", r"\btsh\b|\bt3\b|\bt4\b|thyro|ft3|ft4"),
    ("Vitamins", r"vitamin|\bb12\b|cobalamin|folate|folic|25[- ]?oh|25[- ]?hydroxy"),
    ("Iron", r"\biron\b|ferritin|tibc|transferrin|uibc"),
    ("Electrolytes", r"sodium|potassium|chloride|calcium|magnesium|phosphorus|bicarbonate|\bna\+?\b|\bk\+?\b"),
    ("Blood count", r"h(a)?emoglobin|\bhb\b|\bhgb\b|\brbc\b|\bwbc\b|platelet|\bmcv\b|\bmch\b|\bmchc\b|\bpcv\b|"
                    r"h(a)?ematocrit|neutrophil|lymphocyte|eosinophil|monocyte|basophil|\brdw|\besr\b|\bmpv\b|"
                    r"leucocyte|leukocyte|erythrocyte|red cell|white cell|\btlc\b|\bdlc\b|reticulocyte"),
    ("Inflammation", r"\bcrp\b|c-reactive|hs-crp|homocysteine|\bra\b factor|\baso\b"),
    ("Hormones", r"testosterone|estradiol|prolactin|\blh\b|\bfsh\b|cortisol|progesterone|\bamh\b|\bpth\b"),
    ("Urine", r"urine|specific gravity|pus cell|epithelial|ketone|nitrite|urobilinogen"),
]

# what patients type -> category or test-name pattern (English, Hinglish, Hindi)
ALIASES: list[tuple[str, str]] = [
    (r"\bsugar\b|शुगर|डायबिटीज|diabetes|madhumeh|मधुमेह|glucose|ग्लूकोज", "cat:Diabetes"),
    (r"\bhba1c\b|a1c|3 ?month sugar|teen mahine", r"test:hba1c|glycated|glycosylated"),
    (r"cholesterol|कोलेस्ट्रॉल|कोलेस्ट्रोल|lipid|charbi|चर्बी", "cat:Lipid"),
    (r"\bthyroid\b|थायराइड|थायरॉइड|\btsh\b", "cat:Thyroid"),
    (r"\bliver\b|लिवर|jigar|जिगर|\bsgpt\b|\bsgot\b", "cat:Liver"),
    (r"\bkidney\b|किडनी|gurde|गुर्दे|creatinine|uric", "cat:Kidney"),
    (r"\bb ?12\b|बी12|बी 12", r"test:b12|cobalamin"),
    (r"vitamin ?d|vit ?d\b|विटामिन ?डी|25[- ]?(oh|hydroxy)", r"test:vitamin d|25[- ]?(oh|hydroxy)"),
    (r"\bvitamin|विटामिन", "cat:Vitamins"),
    (r"h(a)?emoglobin|हीमोग्लोबिन|\bhb\b|khoon ki kami|खून की कमी", r"test:h(a)?emoglobin|^hb$|^hgb$"),
    (r"\bcbc\b|blood count|khoon|खून|\bblood test", "cat:Blood count"),
    (r"platelet|प्लेटलेट", "test:platelet"),
    (r"\biron\b|आयरन|ferritin", "cat:Iron"),
    (r"calcium|कैल्शियम", "test:calcium"),
]


def parse_range(ref: str) -> tuple[float | None, float | None]:
    """'13.0 - 17.0' -> (13, 17); '< 200' -> (None, 200); '> 40' -> (40, None); unparseable -> (None, None)."""
    r = (ref or "").replace(",", "").strip()
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?\d+(?:\.\d+)?)", r)
    if m:
        return float(m.group(1)), float(m.group(2))
    m = re.match(r"^\s*(<|<=|≤|upto|up to|less than|below)\s*(-?\d+(?:\.\d+)?)", r, re.I)
    if m:
        return None, float(m.group(2))
    m = re.match(r"^\s*(>|>=|≥|more than|greater than|above)\s*(-?\d+(?:\.\d+)?)", r, re.I)
    if m:
        return float(m.group(2)), None
    return None, None


def to_number(value: str) -> float | None:
    m = NUM_RE.search((value or "").replace(",", ""))
    return float(m.group()) if m else None


def category_of(name: str) -> str:
    n = (name or "").lower()
    for cat, rx in CATEGORIES:
        if re.search(rx, n):
            return cat
    return "Other tests"


@lru_cache(maxsize=1)
def critical_rules() -> list[dict]:
    path = BASE_DIR / "config" / "critical_values.yaml"
    try:
        rules = yaml.safe_load(path.read_text(encoding="utf-8")) or []
    except FileNotFoundError:
        return []
    return [r for r in rules if isinstance(r, dict) and r.get("match")]


def _norm_unit(u: str) -> str:
    return re.sub(r"\s+", "", (u or "").lower()).replace("μ", "µ")


def critical_limit_hit(name: str, value: float | None, unit: str) -> bool:
    if value is None:
        return False
    for rule in critical_rules():
        if not re.search(rule["match"], (name or "").lower()):
            continue
        if _norm_unit(unit) not in {_norm_unit(x) for x in rule.get("units") or []}:
            continue  # never compare across units
        lo, hi = rule.get("low"), rule.get("high")
        if (lo is not None and value < float(lo)) or (hi is not None and value > float(hi)):
            return True
    return False


def assess(t: dict) -> dict:
    """status/severity/marker for one test row (a copy; the stored row is not changed)."""
    out = dict(t)
    ref = t.get("reference_range") or t.get("ref_text") or ""
    lo, hi = parse_range(ref)
    v = to_number(t.get("value", ""))
    status = "unknown"
    if v is not None and (lo is not None or hi is not None):
        status = "low" if lo is not None and v < lo else "high" if hi is not None and v > hi else "normal"
    elif t.get("flag") in ("low", "high", "normal"):
        status = t["flag"]  # printed flag, when the range cannot be parsed
    severity = "normal" if status == "normal" else "unknown" if status == "unknown" else "mild"
    if status in ("low", "high") and v is not None:
        bound = lo if status == "low" else hi
        if bound:
            dev = abs(v - bound) / abs(bound)
            severity = "mild" if dev <= settings.severity_mild_pct / 100 else "moderate"
    if status in ("low", "high") and critical_limit_hit(t.get("test", ""), v, t.get("unit", "")):
        severity = "critical"
    out.update(ref_low=lo, ref_high=hi, status=status, severity=severity, marker=MARKER[severity],
               category=category_of(t.get("test", "")))
    return out


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def enrich(report: dict, older: list[dict] | None = None) -> list[dict]:
    """Assessed tests of a report, de-duplicated (same test+value printed on several pages = once),
    each with `previous` from the newest older report that has the same test."""
    seen: set[tuple] = set()
    out: list[dict] = []
    prev_index: dict[str, dict] = {}
    for o in older or []:
        for t in (o.get("structured") or {}).get("tests", []):
            prev_index.setdefault(_key(t.get("test", "")), {"value": t.get("value"), "unit": t.get("unit", ""),
                                                            "date": o.get("report_date")})
    for t in (report.get("structured") or {}).get("tests", []):
        k = (_key(t.get("test", "")), (t.get("value") or "").replace(" ", ""))
        first = (re.findall(r"[a-z0-9]+", (t.get("test") or "").lower()) or [""])[0]
        k2 = (category_of(t.get("test", "")), first, k[1], _norm_unit(t.get("unit", "")))
        if k in seen or k2 in seen:  # same test printed on several pages, maybe under a slightly different name
            continue
        seen.update((k, k2))
        a = assess(t)
        p = prev_index.get(k[0])
        if p and p.get("value") and _norm_unit(p.get("unit")) == _norm_unit(a.get("unit")):
            pv, cv = to_number(p["value"]), to_number(a["value"])
            trend = "same" if pv == cv else ("up" if (pv is not None and cv is not None and cv > pv) else "down")
            a["previous"] = {**p, "trend": trend}
        out.append(a)
    return out


def counts(tests: list[dict]) -> dict:
    c = {"total": len(tests), "normal": 0, "mild": 0, "attention": 0, "unknown": 0, "critical": 0}
    for t in tests:
        s = t["severity"]
        if s == "normal":
            c["normal"] += 1
        elif s == "mild":
            c["mild"] += 1
        elif s in ("moderate", "critical"):
            c["attention"] += 1
        else:
            c["unknown"] += 1
        c["critical"] += s == "critical"
    assert c["normal"] + c["mild"] + c["attention"] + c["unknown"] == c["total"], "status counts must add up"
    return c


def by_category(tests: list[dict]) -> dict[str, list[dict]]:
    order = [c for c, _ in CATEGORIES] + ["Other tests"]
    groups: dict[str, list[dict]] = {}
    for t in tests:
        groups.setdefault(t["category"], []).append(t)
    return {c: groups[c] for c in order if c in groups}


def resolve_tests(text: str, tests: list[dict]) -> list[dict]:
    """Tests the patient is asking about, via aliases, then direct name matches. [] if none."""
    q = (text or "").lower()
    hits: list[dict] = []
    for rx, target in ALIASES:
        if re.search(rx, q):
            kind, pat = target.split(":", 1)
            if kind == "cat":
                hits += [t for t in tests if t["category"] == pat]
            else:
                hits += [t for t in tests if re.search(pat, t.get("test", "").lower())]
            if hits:
                break
    if not hits:
        words = {w for w in re.findall(r"[a-z0-9]{3,}", q)} - {"what", "this", "kya", "hai", "mera", "meri",
                                                                 "test", "the", "and", "level", "value", "btao",
                                                                 "batao", "report", "about", "tell", "explain"}
        hits = [t for t in tests if any(w in t.get("test", "").lower() for w in words)]
    seen, uniq = set(), []
    for t in hits:
        k = (t.get("test"), t.get("value"))
        if k not in seen:
            seen.add(k)
            uniq.append(t)
    return uniq
