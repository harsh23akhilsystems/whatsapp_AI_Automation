from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class Clarify(IntentHandler):
    """Two tests equally likely ("Did you mean LDL or HDL?"), or a value question without a test."""
    name = "clarify"

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        if q.arg == "unclear":
            out = R.not_sure(ctx.lang)
            return Reply(out.text, out.buttons, intent=self.name, events=["unclear"])
        options = [t for t in c.tests_of(ctx, q.ambiguous)][:3]
        ctx.extra["pending_intent"] = q.arg or "test_info"
        if len(options) >= 2:
            names = c.names_joined([f"*{c.display(t)}*" for t in options], ctx.lang).replace(" and ", " or ")
            text = c.tr(ctx.lang, f"Did you mean {names}?", f"क्या आपका मतलब {names} से है?", f"Aapka matlab {names} hai?")
            return Reply(text, [(f"pick:{t['test']}"[:200], c.display(t)[:20]) for t in options], intent=self.name)
        bad = [t for t in ctx.tests if t["status"] in ("high", "low")][:3]
        text = c.tr(ctx.lang, "Which test do you mean? You can type its name, e.g. *TSH* or *cholesterol*.",
                    "आप किस टेस्ट के बारे में पूछ रहे हैं? नाम लिखिए, जैसे *TSH* या *कोलेस्ट्रॉल*।",
                    "Aap kis test ke baare mein pooch rahe hain? Naam likhiye, jaise *TSH* ya *cholesterol*.")
        buttons = [(f"pick:{t['test']}"[:200], c.display(t)[:20]) for t in bad] or [R.btn(ctx.lang, "all_tests")]
        return Reply(text, buttons, intent=self.name)
