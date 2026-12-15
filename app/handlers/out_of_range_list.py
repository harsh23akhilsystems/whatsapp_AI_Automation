from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class OutOfRangeList(IntentHandler):
    name = "out_of_range_list"
    cues = ("out of range", "abnormal", "kya kya kharab", "kya kharab hai", "kharab", "problem wale", "problem",
            "gadbad", "kya gadbad", "kaun se high", "kaun se low", "which are high", "which are low", "high wale",
            "bad results", "not normal", "range se bahar", "सीमा से बाहर", "क्या खराब है", "गड़बड़")
    priority = 45

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        out = R.out_of_range(ctx.tests, ctx.lang)
        return Reply(out.text, out.buttons, intent=self.name)
