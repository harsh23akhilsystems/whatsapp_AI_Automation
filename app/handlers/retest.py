from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.knowledge.kb_repository import get_kb


@register
class Retest(IntentHandler):
    name = "retest"
    cues = ("dobara test", "dubara test", "phir se test", "retest", "repeat test", "test again", "next test",
            "kab karwau", "kab karwaun", "kab karaun", "kab check", "when should i test", "follow up test",
            "दोबारा टेस्ट", "फिर से टेस्ट")
    priority = 60

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests) or [t for t in ctx.tests if t["status"] in ("high", "low")][:3]
        kb, lines = get_kb(), []
        for t in tests[:4]:
            kt = kb.test(t.get("code") or "")
            if kt and kt.retest_months:
                m = kt.retest_months
                lines.append(c.tr(ctx.lang, f"• *{c.display(t)}*: in about {m} month{'s' if m > 1 else ''}",
                                  f"• *{c.display(t)}*: लगभग {m} महीने बाद", f"• *{c.display(t)}*: lagbhag {m} mahine baad"))
        tail = c.tr(ctx.lang, "Your doctor may advise a different time.", "आपके डॉक्टर अलग समय भी बता सकते हैं।",
                    "Aapke doctor alag samay bhi bata sakte hain.")
        if not lines:
            text = c.tr(ctx.lang, "Usually a routine check-up once a year is enough when results are normal. ",
                        "रिज़ल्ट नॉर्मल हों तो आमतौर पर साल में एक बार जाँच काफ़ी है। ",
                        "Results normal hon to aam taur par saal mein ek baar check-up kaafi hai. ") + tail
        else:
            text = c.tr(ctx.lang, "Usually a repeat test is done:", "आमतौर पर दोबारा टेस्ट:", "Aam taur par dobara test:") \
                + "\n" + "\n".join(lines) + "\n\n" + tail
        return Reply(text, [c.btn(ctx.lang, "get_report", "Get my report", "मेरी रिपोर्ट", "Meri report"),
                            c.talk_btn(ctx.lang)], intent=self.name)
