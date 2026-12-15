"""Small shared helpers: phone validation/masking, PII-safe logging, error recording."""
from __future__ import annotations

import logging
import re

PHONE_RE = re.compile(r"^[1-9]\d{9,14}$")  # E.164 digits without '+'

log = logging.getLogger("labbot")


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
