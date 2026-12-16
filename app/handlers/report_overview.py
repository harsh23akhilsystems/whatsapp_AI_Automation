from __future__ import annotations

import re

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.understanding.normalizer import normalize

_SHORT = re.compile(r"\b(short|brief|quick|small|chhot[ai]|[1-4] ?(min|mins|minutes?))\b")
_DETAILED = re.compile(r"\b(details?|detailed|full|complete|long|poor[ai]|([5-9]|\d\d) ?(min|mins|minutes?))\b")
_HISTORY = re.compile(r"\b(history|yearly|over time|past|\d* ?(years?|months?|saal|mahine))\b")
_ALL_OK = re.compile(r"\b(normal|theek|ok|okay|fine|sahi)\b|नॉर्मल|ठीक")


@register
class ReportOverview(IntentHandler):
    name = "report_overview"
    cues = ("what is this", "whats this", "what's this", "ye kya hai", "yeh kya hai", "kya hai ye", "report kaisi hai",
            "report kaisa hai", "report kaise hai", "sab theek hai", "sab normal hai", "sab kuch normal", "sab kuch theek", "everything normal", "everything ok",
            "everything fine", "all normal", "summary", "summarize",
            "summarise", "explain my report", "report samjhao", "report batao", "report explain", "overall",
            "meri report", "report ke baare mein", "how is my report", "is my report ok", "report theek hai",
            "यह क्या है", "ये क्या है", "रिपोर्ट कैसी है", "सब ठीक है", "रिपोर्ट समझाओ", "सारांश")
    priority = 40

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        if not ctx.interactive_id:
            text = normalize(q.raw, roman=True)
            if _HISTORY.search(text):
                return await self._history(ctx, q)
            if _SHORT.search(text) or _DETAILED.search(text):
                out = (R.short_summary if _SHORT.search(text) else R.detailed_summary)(ctx.report, ctx.tests, ctx.lang)
                return Reply(out.text, out.buttons, intent=self.name)
        yes_no = not ctx.interactive_id and _ALL_OK.search(normalize(q.raw))  # "sab normal hai?"
        out = (R.all_normal_answer if yes_no else R.overview)(ctx.report, ctx.tests, ctx.lang)
        return Reply(out.text, out.buttons, intent=self.name)

    async def _history(self, ctx: TurnContext, q: Question) -> Reply:
        """"my 2 year health summary": a comparison, or an honest "I only have one report"."""
        from app.handlers.registry import get
        if any(t.get("previous") for t in ctx.tests):
            return await get("trend").handle(ctx, Question("trend", raw=q.raw))
        out = R.short_summary(ctx.report, ctx.tests, ctx.lang)
        return Reply(R.only_one_report(ctx.report, ctx.lang) + "\n\n" + out.text, out.buttons, intent=self.name)
