from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class ListTests(IntentHandler):
    name = "list_tests"
    cues = ("list all", "list of tests", "all tests", "all the test", "saare test", "sare test", "sabhi test",
            "sab test", "kaun kaun se test", "which tests", "tests done", "kitne test", "सभी टेस्ट", "सारे टेस्ट")
    priority = 42

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        out = R.all_tests_list(ctx.tests, ctx.lang)
        return Reply(out.text, list_button=out.list_button, sections=out.sections, intent=self.name)


@register
class Category(IntentHandler):
    """A tap on a test group in the list message."""
    name = "category"

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        out = R.category_tests(q.arg, ctx.tests, ctx.lang)
        return Reply(out.text, out.buttons, out.list_button, out.sections, intent=self.name)
