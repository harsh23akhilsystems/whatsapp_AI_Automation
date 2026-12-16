from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class CountTests(IntentHandler):
    """"how many total test in it": the number, straight from the report data."""
    name = "count_tests"
    cues = ("how many test", "how many tests", "how many total test", "how many total tests", "how many parameters",
            "how many results", "how many are normal", "how many are abnormal", "how many abnormal", "how many normal",
            "number of tests", "total test", "total tests", "total kitne test", "kitne test", "kitne total test",
            "test kitne", "tests kitne", "kul test", "kitne abnormal", "count of tests", "कितने टेस्ट", "कुल टेस्ट",
            "टेस्ट कितने", "कुल कितने टेस्ट")
    priority = 58

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        section = c.tests_of(ctx, q.tests) if q.group and not q.from_context else []
        out = R.count_message(section or ctx.tests, ctx.lang, section=c.label(section, ctx.lang) if section else "")
        return Reply(out.text, used_tests=[t["test"] for t in section], intent=self.name)
