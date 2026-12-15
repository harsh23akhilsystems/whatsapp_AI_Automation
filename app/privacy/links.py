"""Signed, expiring links to a report PDF: {PUBLIC_BASE_URL}/r/<token>. Used when WhatsApp cannot carry the
PDF (SMS / e-mail fallback, file too large). Needs PUBLIC_BASE_URL and LINK_SECRET; otherwise no link is made.
The token holds only the report ID and expiry, signed with HMAC-SHA256; every opening is audited."""
from __future__ import annotations

import base64
import hashlib
import hmac
import time

from app.config import settings


def _sign(body: str) -> str:
    mac = hmac.new(settings.link_secret.encode(), body.encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:18]).decode().rstrip("=")


def enabled() -> bool:
    return bool(settings.public_base_url and settings.link_secret)


def make(report_id: str, hours: float | None = None, now: float | None = None) -> str | None:
    if not enabled():
        return None
    exp = int((now or time.time()) + 3600 * (hours if hours is not None else settings.link_valid_hours))
    body = base64.urlsafe_b64encode(f"{report_id}|{exp}".encode()).decode().rstrip("=")
    return f"{settings.public_base_url.rstrip('/')}/r/{body}.{_sign(body)}"


def verify(token: str, now: float | None = None) -> str | None:
    """The report ID if the token is genuine and not expired, else None."""
    if not settings.link_secret or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    if not hmac.compare_digest(sig, _sign(body)):
        return None
    try:
        rid, exp = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)).decode().rsplit("|", 1)
    except (ValueError, UnicodeDecodeError):
        return None
    return rid if int(exp) >= (now or time.time()) else None
