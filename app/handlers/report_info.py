from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class ReportInfo(IntentHandler):
    """Report date, sample date, patient details: printed on the report, no AI."""
    name = "report_info"
    cues = ("report date", "date of report", "date of my report", "report ki date", "report kab ki", "report kis din",
            "report kis date", "when was the report", "when was my report", "when was this report", "when was the test done",
            "when was my test done", "test kab hua", "sample kab", "sample date", "sample type", "patient name", "patient details",
            "patient info", "whose report", "kiski report", "report kiski", "kiske naam", "name on the report",
            "age on the report", "referred by", "रिपोर्ट कब की", "रिपोर्ट की तारीख", "किसकी रिपोर्ट")
    priority = 57

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        return Reply(R.report_info(ctx.report, ctx.tests, ctx.lang).text, intent=self.name)
