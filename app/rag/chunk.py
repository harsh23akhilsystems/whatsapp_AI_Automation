"""Report text -> searchable notes. Test rows never get here as text: they are one tiny chunk each (ingest.py)."""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from app.reports.catalog import CATEGORIES, category_of
from app.reports.line_parser import is_row

DOCTOR = "Doctor's note"
SIZE, OVERLAP = 300, 40                      # tokens
SEPARATORS = ("\n\n", "\n", ". ", "। ", " ")  # section headings are split first, in `sections`
_PAGE = re.compile(r"^\[Page (\d+)\]\s*$", re.M)
_NOTE_WORD = re.compile(r"comment|interpretation|impression|remark|\bnotes?\b|advi[cs]e|suggest|correlat|recommend|टिप्पणी|सलाह", re.I)
_BOILERPLATE = re.compile(
    r"disclaimer|terms (?:and|&) conditions|all rights reserved|methodolog|principle of the (?:test|method)|about (?:us|the lab)|"
    r"nabl|accredit|scan (?:the )?qr|customer care|toll[- ]?free|table of contents|thank you for choosing|medico[- ]?legal|"
    r"jurisdiction|not valid for|sample (?:rejection|stability)|smart report|home collection", re.I)
_LINE_NOISE = re.compile(
    r"^\W*(?:page \d+|\*+\s*end of report|end of report|test name\b.*(?:result|value)|investigation\b.*result|"
    r"(?:patient|name|age|sex|gender|ref(?:erred)?\.? by|sample (?:id|type|collected)|collected|received|reported|report (?:id|date)|"
    r"reg(?:istration)?\.? (?:no|date)|barcode|uhid|lab (?:no|id)|mobile|phone|email|address)\b.{0,90}:)", re.I)


@dataclass
class Note:
    section: str
    page: int
    text: str


def tokens(text: str) -> int:
    """Estimate, on the high side (Hindi uses about one token per 2 characters, Latin script per 4)."""
    hindi = sum("ऀ" <= ch <= "ॿ" for ch in text)
    return hindi // 2 + (len(text) - hindi) // 4 + 1


def pages(raw_text: str) -> dict[int, str]:
    parts = _PAGE.split(raw_text or "")
    if len(parts) < 3:
        return {1: raw_text or ""}
    return {int(parts[i]): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def is_boilerplate(text: str) -> bool:
    """Cover, disclaimer or method pages: no results, no comments, several boilerplate phrases (or almost no text)."""
    if any(is_row(x) for x in text.splitlines()):
        return False
    hits = len({m.group().lower() for m in _BOILERPLATE.finditer(text)})
    return hits >= 2 or (not _NOTE_WORD.search(text) and (hits >= 1 or len(text.split()) < 25))


def _heading(line: str) -> tuple[str, str] | None:
    """("Thyroid", rest of the line) if the line starts a section: "THYROID PROFILE", "Comment (Lipid): High TG..." """
    s = line.strip(" *#_-\t")
    m = re.match(r"^([A-Za-z][A-Za-z0-9 /&()'’\-]{2,48}?)\s*:(?!\d)\s*(.*)$", s)
    head, rest = (m[1], m[2]) if m else (s, "")
    words = head.split()
    if not words or len(words) > 7 or (not m and (re.search(r"\d|[.,;]$", head) or not (head.isupper() or head.istitle()))):
        return None
    if re.search(r"\b(?:doctor|physician|consultant|clinician)", head, re.I):
        return DOCTOR, rest
    cat = category_of(head)
    if cat == "Other tests":
        cat = next((c for c, _ in CATEGORIES if c.lower() in head.lower()), "")
        if not cat and not _NOTE_WORD.search(head) and not re.search(r"profile|panel|test|examination|count", head, re.I):
            return None
    return cat, rest if m else ""


def _noise(all_pages: dict[int, str]) -> set[str]:
    """Letterhead / footer lines: the same line on most pages."""
    if len(all_pages) < 3:
        return set()
    seen = Counter(x for t in all_pages.values() for x in {ln.strip() for ln in t.splitlines()} if x)
    return {x for x, n in seen.items() if n >= max(3, round(0.6 * len(all_pages)))}


def sections(raw_text: str) -> list[Note]:
    """Narrative text only (comments, interpretations, notes), grouped under its section heading."""
    ps = pages(raw_text)
    repeated = _noise(ps)
    out: list[Note] = []
    cat = ""
    for no, text in ps.items():
        if is_boilerplate(text):
            continue
        cur: list[str] = []

        def flush(cat: str, no: int = no, cur: list[str] = cur) -> None:
            body = re.sub(r"\n{3,}", "\n\n", "\n".join(cur)).strip()
            if len(re.findall(r"[^\W\d_]{2,}", body)) >= 4:  # at least a short sentence
                out.append(Note(cat or _section_of(body), no, body))
            cur.clear()
        for line in text.splitlines():
            s = line.strip()
            if s in repeated or _LINE_NOISE.match(s) or is_row(s):
                continue
            h = _heading(s)
            if h:
                flush(cat)
                cat = h[0] or cat
                if h[1]:
                    cur.append(h[1])
            else:
                cur.append(s)
        flush(cat)
    return out


def _section_of(body: str) -> str:
    cat = category_of(body)
    return "" if cat == "Other tests" else cat


def split(text: str, size: int = SIZE, overlap: int = OVERLAP) -> list[str]:
    """Recursive: the coarsest separator that gives small enough pieces, then neighbours are merged up to `size`
    with `overlap` tokens repeated from the piece before."""
    pieces = _pieces(text.strip(), size, SEPARATORS)
    out: list[str] = []
    cur = ""
    for p in pieces:
        if cur and tokens(cur + p) > size:
            out.append(cur.strip())
            cur = _tail(cur, overlap)
        cur += p
    if cur.strip():
        out.append(cur.strip())
    return out


def _pieces(text: str, size: int, seps: tuple[str, ...]) -> list[str]:
    if tokens(text) <= size - OVERLAP or not seps:
        return [text] if text else []
    parts = text.split(seps[0])
    parts = [p + seps[0] for p in parts[:-1]] + [parts[-1]]
    return [x for p in parts if p for x in _pieces(p, size, seps[1:])]


def _tail(text: str, n: int) -> str:
    words = text.split()
    out: list[str] = []
    while words and tokens(" ".join([words[-1], *out])) <= n:
        out.insert(0, words.pop())
    return " ".join(out) + " " if out else ""
