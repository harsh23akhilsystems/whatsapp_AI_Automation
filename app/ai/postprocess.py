"""Last step before a free-form (LLM) reply goes to WhatsApp.

- removes page references and internal/technical terms the patient should never see
- casual Hinglish: replaces stiff textbook-Hindi words with everyday ones
- WhatsApp formatting (no markdown headers/tables, single-asterisk bold)
- splits long replies into messages of <= MAX_MESSAGE_CHARS at paragraph boundaries
"""
from __future__ import annotations

import re

from app.ai import guardrails as G
from app.config import settings

_PAGE_PAREN = re.compile(r"\s*\((?:[^()]*?\b(?:page|pages|pg|पेज|पृष्ठ)\b[^()]*?)\)", re.I)
_PAGE_PHRASE = re.compile(
    r"\s*\b(?:on|in|at|see|from)?\s*(?:page|pages|pg)\.?\s*\d+(?:\s*(?:,|and|aur|or|&|-|–)\s*\d+)*"
    r"(?:\s+(?:of your report|par|pe|mein|me|पर|में))?|\s*(?:पेज|पृष्ठ)\s*\d+(?:\s*(?:,|और|-)\s*\d+)*\s*(?:पर|में)?",
    re.I)
# sentences that describe internal processing - dropped entirely
_INTERNAL = re.compile(
    r"\b(pdf text|text layer|pages? (you|that you) (attached|sent)|attached pages|extract(ed|ion)?|pars(ed|ing)|"
    r"\bocr\b|ai model|language model|structured values|reading status|report_pages|json|system prompt|"
    r"\d+ pages|only page numbers|could not be read automatically|other pages?|these pages?|this page|"
    r"pages?)\b|पेज|पृष्ठ", re.I)
_HINGLISH_FIX = [  # stiff/shuddh -> everyday Hinglish
    (r"\bsamanya tips?\b", "general tip"), (r"\bkripya\b", "please"), (r"\bpushti karein\b", "confirm kar lijiye"), (r"\bpushti\b", "confirm"),
    (r"\bsamanya\b", "normal"), (r"\bsantulit aahar\b", "balanced khana"), (r"\bsevan\b", "lena"),
    (r"\bparamarsh\b", "salah"), (r"\bchikitsak\b", "doctor"), (r"\bupchar\b", "treatment"),
    (r"\bmadadgar\b", "faydemand"), (r"\bjalyojan\b", "paani"), (r"\bvyayam\b", "exercise"),
    (r"\bstar\b(?= (kam|zyada|normal|high|low))", "level"),
]


def _drop_internal_sentences(text: str) -> str:
    out = []
    for para in text.split("\n"):
        sents = re.split(r"(?<=[.!?।])\s+", para)
        keep = [s for s in sents if not _INTERNAL.search(s)]
        out.append(" ".join(keep))
    return "\n".join(out)


def clean(text: str, lang: str) -> str:
    t = _PAGE_PAREN.sub("", text or "")
    t = _PAGE_PHRASE.sub("", t)
    t = _drop_internal_sentences(t)
    if lang == "hinglish":
        for rx, rep in _HINGLISH_FIX:
            t = re.sub(rx, rep, t, flags=re.I)
        t = re.sub(r"(^|[.!?]\s+|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), t)
    t = re.sub(r"[ \t]+([,.!?।])", r"\1", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    return G.whatsapp_format(t).strip()


def split_messages(text: str, limit: int | None = None) -> list[str]:
    """Split at blank lines (then lines, then sentences) into chunks of <= limit chars; max 3 messages."""
    limit = limit or settings.max_message_chars
    text = G.truncate(text, limit * 3)
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    cur = ""
    for block in re.split(r"\n\s*\n", text):
        pieces = [block] if len(block) <= limit else re.split(r"(?<=[.!?।])\s+|\n", block)
        for p in pieces:
            sep = "\n\n" if p is block else " "
            if cur and len(cur) + len(sep) + len(p) > limit:
                parts.append(cur.strip())
                cur = p
            else:
                cur = f"{cur}{sep}{p}" if cur else p
    if cur.strip():
        parts.append(cur.strip())
    if len(parts) > 3:  # never more than 3 messages in a row
        parts = parts[:2] + [G.truncate(parts[2] + " " + parts[3], limit)]
    return parts
