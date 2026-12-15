"""Pathologist sign-off of the clinical content. The bot runs without it, but warns at startup, on the admin
page and in CI (scripts/check_signoff.py) until both files carry reviewed_by + reviewed_on."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import yaml

from app.config import BASE_DIR

FILES = {"knowledge base": BASE_DIR / "app" / "knowledge" / "tests_kb.yaml",
         "critical value limits": BASE_DIR / "config" / "critical_values.yaml"}
MAX_AGE_DAYS = 365


def _meta(path: Path) -> dict:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if isinstance(data, dict) else {}


def problems(today: date | None = None) -> list[str]:
    today = today or date.today()
    out = []
    for label, path in FILES.items():
        try:
            m = _meta(path)
        except FileNotFoundError:
            out.append(f"{label}: file missing ({path.name})")
            continue
        who, when = str(m.get("reviewed_by") or "").strip(), m.get("reviewed_on")
        if not who or not when:
            out.append(f"{label} ({path.name}) is not signed off: set reviewed_by and reviewed_on")
            continue
        d = when if isinstance(when, date) else datetime.strptime(str(when), "%Y-%m-%d").date()
        if (today - d).days > MAX_AGE_DAYS:
            out.append(f"{label} ({path.name}) was last reviewed on {d}: due for re-review")
    return out
