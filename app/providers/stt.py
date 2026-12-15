"""Speech-to-text for voice notes. Default: not configured -> the patient is asked (kindly) to type."""
from __future__ import annotations

from typing import Protocol

from app.config import settings


class SpeechToText(Protocol):
    name: str

    async def transcribe(self, audio: bytes, mime: str, lang_hint: str = "") -> str: ...


class NotConfigured:
    name = "none"

    async def transcribe(self, audio: bytes, mime: str, lang_hint: str = "") -> str:
        raise NotImplementedError("speech-to-text is not configured (STT_PROVIDER)")


_impl: SpeechToText | None = None


def get_stt() -> SpeechToText | None:
    """The configured provider, or None. A real provider is registered with set_stt() at startup."""
    if _impl is not None:
        return _impl
    return None if settings.stt_provider in ("", "none") else NotConfigured()


def set_stt(impl: SpeechToText | None) -> None:
    global _impl
    _impl = impl
