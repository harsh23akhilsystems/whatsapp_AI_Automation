"""Critical values answered in chat also alert the lab (once per report; see alerts.alert)."""
from __future__ import annotations

from app import alerts
from app.domain.models import TurnContext


async def alert_if_critical(ctx: TurnContext, tests: list[dict]) -> None:
    if any(t.get("severity") == "critical" for t in tests):
        await alerts.alert("critical_value", ctx.phone, report_id=ctx.report.get("report_id"),
                           reason="patient asked about a critical value")
