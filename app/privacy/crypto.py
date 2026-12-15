"""Encryption at rest for stored report PDFs (DATA_ENCRYPTION_KEY, a Fernet key).

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Without a key PDFs are stored as before (MongoDB disk encryption is then the only protection: see
docs/config_reference.md). Sealed blobs start with b"ENC1:" so old plain PDFs keep working."""
from __future__ import annotations

from functools import lru_cache

from cryptography.fernet import Fernet

from app.config import settings

PREFIX = b"ENC1:"


@lru_cache(maxsize=4)
def _fernet(key: str) -> Fernet:
    return Fernet(key.encode())


def enabled() -> bool:
    return bool(settings.data_encryption_key)


def seal(data: bytes) -> bytes:
    if not data or not enabled():
        return data
    return PREFIX + _fernet(settings.data_encryption_key).encrypt(data)


def unseal(data: bytes) -> bytes:
    if not data.startswith(PREFIX):
        return data
    if not enabled():
        raise RuntimeError("stored PDF is encrypted but DATA_ENCRYPTION_KEY is not set")
    return _fernet(settings.data_encryption_key).decrypt(data[len(PREFIX):])
