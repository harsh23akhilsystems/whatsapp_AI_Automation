from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class NotInReport(IntentHandler):
    """The patient asks for a test this report doesn't have: say so plainly; never guess a value."""
    name = "not_in_report"

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        if (ctx.report.get("extraction") or {}).get("status") not in (None, "completed"):
            from app.handlers.registry import get
            return await get("open_question").handle(ctx, q)  # the AI is told which pages are missing
        names = c.names_joined([f"*{n}*" for n in q.missing[:3]], ctx.lang)
        text = c.tr(ctx.lang, f"{names} is not part of this report, so I can't tell you a value for it.",
                    f"{names} इस रिपोर्ट में नहीं है, इसलिए मैं इसकी वैल्यू नहीं बता सकता।",
                    f"{names} is report mein nahi hai, isliye main iski value nahi bata sakta.")
        text += "\n\n" + c.tr(ctx.lang, "If you'd like this test, the lab team can help you book it.",
                              "यह टेस्ट करवाना हो तो लैब टीम बुक करने में मदद करेगी।",
                              "Yeh test karwana ho to lab team book karne mein madad karegi.")
        return Reply(text, [R.btn(ctx.lang, "all_tests"), R.btn(ctx.lang, "summary"), c.talk_btn(ctx.lang)],
                     intent=self.name, events=["not_in_report"])
