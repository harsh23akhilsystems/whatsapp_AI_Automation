from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class ReportOverview(IntentHandler):
    name = "report_overview"
    cues = ("what is this", "whats this", "what's this", "ye kya hai", "yeh kya hai", "kya hai ye", "report kaisi hai",
            "report kaisa hai", "report kaise hai", "sab theek hai", "sab normal hai", "summary", "summarize",
            "summarise", "explain my report", "report samjhao", "report batao", "report explain", "overall",
            "meri report", "report ke baare mein", "how is my report", "is my report ok", "report theek hai",
            "यह क्या है", "ये क्या है", "रिपोर्ट कैसी है", "सब ठीक है", "रिपोर्ट समझाओ", "सारांश")
    priority = 40

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        out = R.overview(ctx.report, ctx.tests, ctx.lang)
        return Reply(out.text, out.buttons, intent=self.name)
