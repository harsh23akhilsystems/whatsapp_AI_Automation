"""Small shared helpers: phone validation/masking, PII-safe logging, error recording."""
from __future__ import annotations

import logging
import re

PHONE_RE = re.compile(r"^[1-9]\d{9,14}$")  # E.164 digits without '+'

log = logging.getLogger("labbot")


_NOT_NAMES = {"test", "testing", "patient", "user", "name", "na", "nil", "none", "null", "unknown", "abc", "xyz",
              "asdf", "qwerty", "demo", "sample", "dummy", "self", "customer", "client", "mr", "mrs", "ms", "dr"}
_TITLES = re.compile(r"^(mr|mrs|ms|miss|dr|shri|smt|kumari|master|baby)\.?\s+", re.I)


def usable_first_name(full: str | None) -> str:
    """The first name if it looks like a real name, else "" (greet without a name).
    Rejected: digits or symbols, < 2 letters, placeholder words ("test", "patient"), repeated letters or
    syllables ("Tytyty", "Aaaa", "Abab"), no vowel in a Latin name ("Xyz")."""
    n = _TITLES.sub("", (full or "").strip())
    n = _TITLES.sub("", n)
    word = n.split()[0].strip(".,'-") if n.split() else ""
    if len(word) < 2 or re.search(r"[^A-Za-z\u0900-\u097F'-]", word) or word.lower() in _NOT_NAMES:
        return ""
    low = word.lower()
    if re.fullmatch(r"(.{1,3})\1{2,}.{0,2}", low) or len(set(low)) == 1:  # tytyty, ababab, aaaa
        return ""
    if low.isascii() and len(low) >= 3 and not re.search(r"[aeiouy]", low):
        return ""
    return word.title() if word.isascii() else word


def normalize_phone(raw: str) -> str:
    return re.sub(r"[\s\-()+]", "", raw or "")


def is_valid_phone(phone: str) -> bool:
    return bool(PHONE_RE.match(phone or ""))


def mask_phone(phone: str | None) -> str:
    if not phone:
        return "<none>"
    p = str(phone)
    if len(p) <= 6:
        return "*" * len(p)
    return p[:2] + "*" * (len(p) - 6) + p[-4:]


def record_error(source: str, message: str) -> None:
    """Persist an error for /admin/status (message must already be PII-safe)."""
    from app import db

    log.error("[%s] %s", source, message)
    try:
        db.insert("error_log", {"source": source, "message": message[:2000]})
    except Exception:  # pragma: no cover - never let error logging crash a request
        log.exception("failed to record error")


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
