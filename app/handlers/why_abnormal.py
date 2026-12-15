from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import _llm
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.knowledge.kb_repository import get_kb


def causes_template(tests: list[dict], lang: str) -> str:
    kb, lines = get_kb(), []
    for t in tests[:2]:
        kt = kb.test(t.get("code") or "")
        if not kt:
            continue
        causes = kt.causes_high if t["status"] == "high" else kt.causes_low
        if causes:
            head = c.tr(lang, f"Common reasons for {c.status_word(t, lang)} *{c.display(t)}*:",
                        f"*{c.display(t)}* {c.status_word(t, lang)} होने के आम कारण:",
                        f"*{c.display(t)}* {c.status_word(t, lang)} hone ke aam kaaran:")
            lines.append(head + "\n" + "\n".join(f"• {x}" for x in causes[:4]))
    return "\n\n".join(lines)


@register
class WhyAbnormal(IntentHandler):
    name = "why_abnormal"
    cues = ("kyon", "kyun", "why", "reason", "kaaran", "karan", "wajah", "kis wajah", "kaise hua", "kyon badha",
            "kyu high", "why high", "why low", "cause", "causes", "क्यों", "कारण", "वजह")
    priority = 55
    needs_tests = True
    uses_llm = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = [t for t in c.tests_of(ctx, q.tests) if t["status"] in ("high", "low")] or \
            [t for t in ctx.tests if t["status"] in ("high", "low") and t["severity"] != "mild"][:2]
        if not tests:
            text = c.tr(ctx.lang, "These results are in the normal range, so there is nothing to explain 🟢",
                        "ये रिज़ल्ट नॉर्मल रेंज में हैं 🟢", "Yeh results normal range mein hain 🟢")
            return Reply(text, intent=self.name)
        gen = await _llm.generate(ctx, q.raw, focus=tests, intent=self.name,
                                  task="Give the common reasons from KNOWLEDGE only (3-4 bullets), in plain words, "
                                       "then one line that the doctor will find the exact cause.")
        buttons = [c.diet_btn(tests[0].get("group", ""), ctx.lang), c.talk_btn(ctx.lang)] \
            if tests[0].get("group") else [c.talk_btn(ctx.lang)]
        if gen and gen.text:
            gen.buttons, gen.used_tests = buttons, [t["test"] for t in tests]
            return gen
        tail = c.doctor_nudge(tests, ctx.lang)
        return Reply(causes_template(tests, ctx.lang) + (f"\n\n{tail}" if tail else ""), buttons,
                     used_tests=[t["test"] for t in tests], intent=self.name, events=["fallback_kb"])
