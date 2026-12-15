from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class ReferenceRange(IntentHandler):
    name = "reference_range"
    cues = ("normal range", "range kya", "range kya hai", "kitna hona chahiye", "kitna hona", "hona chahiye",
            "should be", "what should my", "ideal", "normal value", "normal level", "reference range", "limit", "सामान्य सीमा",
            "कितना होना चाहिए", "रेंज")
    priority = 50
    needs_tests = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests)
        if not tests:
            from app.handlers.registry import get
            return await get("clarify").handle(ctx, q)
        lines = []
        for t in tests:
            rp = c.range_phrase(t, ctx.lang) or c.tr(ctx.lang, "no range printed for this test",
                                                      "इस टेस्ट की रेंज नहीं दी गई", "is test ki range nahi di gayi")
            unit = f" {t['unit']}" if t.get("unit") else ""
            yours = c.tr(ctx.lang, "yours", "आपका", "aapka")
            lines.append(f"• *{c.display(t)}:* {rp}{unit} ({yours} {t['value']} {t['marker']})")
        return Reply("\n".join(lines), c.followup_buttons(tests, ctx.lang), used_tests=[t["test"] for t in tests],
                     intent=self.name)
