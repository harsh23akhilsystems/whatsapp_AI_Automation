"""Handler registry (Open/Closed): handlers register themselves; understanding reads their cues."""
from __future__ import annotations

import importlib
import pkgutil
from typing import TypeVar

from app.handlers.base import IntentHandler

_HANDLERS: dict[str, IntentHandler] = {}
H = TypeVar("H", bound=type[IntentHandler])


def register(cls: H) -> H:
    _HANDLERS[cls.name] = cls()
    return cls


def _load_all() -> None:
    import app.handlers as pkg
    for m in pkgutil.iter_modules(pkg.__path__):
        if m.name not in ("base", "registry", "common") and not m.name.startswith("_"):
            importlib.import_module(f"app.handlers.{m.name}")


def handlers() -> dict[str, IntentHandler]:
    if not _HANDLERS:
        _load_all()
    return _HANDLERS


def get(name: str) -> IntentHandler:
    return handlers().get(name) or handlers()["open_question"]
