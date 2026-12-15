"""SMS / e-mail fallback when WhatsApp cannot deliver. Default: not configured -> staff are alerted instead."""
from __future__ import annotations

from typing import Protocol


class Notifier(Protocol):
    name: str

    async def send(self, to: str, text: str) -> bool: ...


_sms: Notifier | None = None
_email: Notifier | None = None


def get_sms() -> Notifier | None:
    return _sms


def get_email() -> Notifier | None:
    return _email


def set_providers(sms: Notifier | None = None, email: Notifier | None = None) -> None:
    global _sms, _email
    _sms, _email = sms, email
