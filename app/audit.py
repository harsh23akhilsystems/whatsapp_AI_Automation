"""Audit trail (collection `audit_log`): who/what touched a patient's data or was alerted, and when.

Used for DPDP access logs, critical-value alerts and call-backs, consent changes, deliveries and deletions.
Entries hold the phone (needed to answer "show my access log"), never report values or message text.
"""
from __future__ import annotations

import logging

from app import db
from app.utils import mask_phone

_log = logging.getLogger("labbot.audit")


def log(action: str, *, phone: str | None = None, report_id: str | None = None, actor: str = "system",
              details: dict | None = None) -> int | None:
    try:
        return db.insert("audit_log", {"action": action, "phone": phone, "report_id": report_id, "actor": actor,
                                       "details": details or {}})
    except Exception:  # noqa: BLE001 - auditing must never break a patient reply; the failure itself is logged
        _log.exception("audit write failed (%s for %s)", action, mask_phone(phone or ""))
        return None


