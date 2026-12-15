"""Helpers for reading lab-report PDFs, used by app/reports/pipeline.py (the whole-document reader) and
by a PDF a patient sends in chat:
  - pdfplumber -> raw text + tables (extract_pdf)
  - rule-based table parser, no AI (rule_based_parse)
  - flags recomputed from numeric reference ranges (compute_flag)
  - validation: every value must literally appear in the raw text (validate_tests)
"""
from __future__ import annotations

import io
import logging
import re
from pathlib import Path

import pdfplumber

log = logging.getLogger("labbot.extract")

NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def extract_pdf(src: str | Path | bytes) -> tuple[str, list[list[list[str]]]]:
    """Text and tables from a PDF given as a path or as raw bytes."""
    texts: list[str] = []
    tables: list[list[list[str]]] = []
    with pdfplumber.open(io.BytesIO(src) if isinstance(src, (bytes, bytearray)) else str(src)) as pdf:
        for page in pdf.pages:
            texts.append(page.extract_text() or "")
            for tbl in page.extract_tables() or []:
                tables.append([[(c or "").strip() for c in row] for row in tbl])
    return "\n".join(texts).strip(), tables


def _to_float(s: str) -> float | None:
    m = NUM_RE.search((s or "").replace(",", ""))
    return float(m.group()) if m else None


def compute_flag(value: str, ref: str) -> str | None:
    """Return low/normal/high from a numeric reference range, or None if not computable."""
    v = _to_float(value)
    if v is None or not ref:
        return None
    r = ref.replace(",", "").strip()
    m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(-?\d+(?:\.\d+)?)\s*$", r)
    if m:
        lo, hi = float(m.group(1)), float(m.group(2))
        return "low" if v < lo else "high" if v > hi else "normal"
    m = re.match(r"^\s*(<|<=|≤|upto|up to|less than)\s*(-?\d+(?:\.\d+)?)\s*$", r, re.I)
    if m:
        lim = float(m.group(2))
        strict = m.group(1) in ("<", "less than")
        return "high" if (v >= lim if strict else v > lim) else "normal"
    m = re.match(r"^\s*(>|>=|≥|more than|greater than)\s*(-?\d+(?:\.\d+)?)\s*$", r, re.I)
    if m:
        lim = float(m.group(2))
        strict = m.group(1) in (">", "more than", "greater than")
        return "low" if (v <= lim if strict else v < lim) else "normal"
    return None


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "").lower()


def rule_based_parse(tables: list[list[list[str]]]) -> list[dict]:
    tests: list[dict] = []
    for tbl in tables:
        if not tbl:
            continue
        header = [h.lower() for h in tbl[0]]
        idx: dict[str, int] = {}
        for i, h in enumerate(header):
            if "test" in h or "investigation" in h or "parameter" in h:
                idx.setdefault("test", i)
            elif "result" in h or "value" in h or "observed" in h:
                idx.setdefault("value", i)
            elif "unit" in h:
                idx.setdefault("unit", i)
            elif "range" in h or "reference" in h or "interval" in h:
                idx.setdefault("ref", i)
            elif "flag" in h:
                idx.setdefault("flag", i)
        if "test" not in idx or "value" not in idx:
            continue
        for row in tbl[1:]:
            def col(k: str, idx: dict = idx, row: list = row) -> str:
                i = idx.get(k)
                return row[i] if i is not None and i < len(row) else ""

            name, value = col("test"), col("value")
            if not name or _to_float(value) is None:
                continue
            ref = col("ref")
            raw_flag = col("flag").strip().upper()
            flag = compute_flag(value, ref) or {"H": "high", "L": "low"}.get(raw_flag[:1], "unknown")
            tests.append({"test": name, "section": "", "value": value, "unit": col("unit"),
                          "reference_range": ref, "flag": flag})
    return tests


def code_summary(tests: list[dict]) -> str:
    abn = [f"{t['test']} ({t['flag']})" for t in tests if t.get("flag") in ("low", "high")]
    if not tests:
        return "Structured values could not be read from this report."
    if not abn:
        return f"All {len(tests)} listed values are within the reference range."
    return f"{len(abn)} of {len(tests)} values are outside the reference range: " + ", ".join(abn) + "."


def validate_tests(tests: list[dict], raw_text: str) -> tuple[list[dict], int]:
    """Keep only tests whose value literally appears in the report text; fix flags."""
    hay = _squash(raw_text)
    kept, dropped = [], 0
    for t in tests:
        if not isinstance(t, dict):
            dropped += 1
            continue
        value = str(t.get("value", "")).strip()
        name = str(t.get("test", "")).strip()
        if not value or not name or _squash(value) not in hay:
            dropped += 1
            continue
        ref = str(t.get("reference_range", "") or "").strip()
        flag = compute_flag(value, ref) or (t.get("flag") if t.get("flag") in ("low", "normal", "high") else "unknown")
        kept.append({"test": name, "section": str(t.get("section", "") or ""), "value": value,
                     "unit": str(t.get("unit", "") or ""), "reference_range": ref, "flag": flag})
    return kept, dropped
