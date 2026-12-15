"""Lab office hours (OFFICE_HOURS=09:00-19:00, OFFICE_DAYS=Mon-Sat, OFFICE_TZ=Asia/Kolkata)."""
from __future__ import annotations

from datetime import datetime, time
from zoneinfo import ZoneInfo

from app.config import settings

_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _days() -> set[int]:
    spec = (settings.office_days or "Mon-Sat").lower().replace(" ", "")
    out: set[int] = set()
    for part in spec.split(","):
        a, _, b = part.partition("-")
        if a[:3] not in _DAYS:
            continue
        i, j = _DAYS.index(a[:3]), _DAYS.index((b or a)[:3]) if (b or a)[:3] in _DAYS else _DAYS.index(a[:3])
        out.update(range(i, j + 1) if i <= j else [*range(i, 7), *range(0, j + 1)])
    return out


def _hours() -> tuple[time, time]:
    a, _, b = (settings.office_hours or "09:00-19:00").partition("-")
    return time.fromisoformat(a.strip()), time.fromisoformat(b.strip())


def is_open(now: datetime | None = None) -> bool:
    now = (now or datetime.now(ZoneInfo("UTC"))).astimezone(ZoneInfo(settings.office_tz))
    start, end = _hours()
    return now.weekday() in _days() and start <= now.time() < end


def hours_text() -> str:
    start, end = _hours()
    def f(t: time) -> str:
        return t.strftime("%I:%M %p").lstrip("0").replace(":00", "")
    return f"{f(start)}–{f(end)}, {settings.office_days}"
