"""Critical values answered in chat run the critical-value protocol (once per report; app/safety/critical.py)."""
from __future__ import annotations

from app.domain.models import TurnContext
from app.safety import critical


async def alert_if_critical(ctx: TurnContext, tests: list[dict]) -> None:
    if any(t.get("severity") == "critical" for t in tests):
        ctx.extra["critical_discussed"] = True
        await critical.on_critical(ctx.phone, ctx.report.get("report_id") or "", tests, "chat")
