from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.knowledge.kb_repository import get_kb
from app.reports.catalog import to_number


@register
class Units(IntentHandler):
    name = "units"
    cues = ("mmol", "mg dl", "mgdl", "unit", "units", "convert", "conversion", "badlo", "ng ml", "nmol", "si unit")
    priority = 65
    needs_tests = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests)
        lines = []
        for t in tests[:4]:
            kt = get_kb().test(t.get("code") or "")
            v = to_number(t["value"])
            if kt and kt.si and v is not None and t.get("unit", "").lower() == kt.si["from"].lower():
                lines.append(f"• *{c.display(t)}:* {t['value']} {t['unit']} = {v * kt.si['factor']:.2f} {kt.si['to']}")
        if not lines:
            text = c.tr(ctx.lang, "I can convert cholesterol, triglycerides, sugar and uric acid between mg/dL and mmol/L. Which test?",
                        "मैं कोलेस्ट्रॉल, ट्राइग्लिसराइड, शुगर और यूरिक एसिड को mg/dL और mmol/L में बदल सकता हूँ। कौन सा टेस्ट?",
                        "Main cholesterol, triglycerides, sugar aur uric acid ko mg/dL aur mmol/L mein badal sakta hoon. Kaunsa test?")
            return Reply(text, [c.talk_btn(ctx.lang)], intent=self.name)
        return Reply("\n".join(lines), used_tests=[t["test"] for t in tests[:4]], intent=self.name)
