from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.knowledge.kb_repository import get_kb


@register
class TestPrep(IntentHandler):
    name = "test_prep"
    cues = ("fasting", "khali pet", "khaali pet", "fasting zaroori", "bhookha", "bhukha", "empty stomach",
            "before the test", "test se pehle", "preparation", "kya khake", "khana kha ke", "फास्टिंग", "खाली पेट")
    priority = 60

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests) or ctx.tests
        kb = get_kb()
        need = [(c.display(t), kb.test(t.get("code") or "").fasting_hours) for t in tests  # type: ignore[union-attr]
                if kb.test(t.get("code") or "") and kb.test(t.get("code") or "").fasting_hours]  # type: ignore[union-attr]
        uniq = list(dict.fromkeys(need))[:4]
        if not uniq:
            text = c.tr(ctx.lang, "No, these tests don't need fasting.", "नहीं, इन टेस्ट के लिए खाली पेट रहना ज़रूरी नहीं।",
                        "Nahi, in tests ke liye fasting zaroori nahi.")
        else:
            lines = [c.tr(ctx.lang, f"• *{n}*: {h} hours without food (water is fine)",
                          f"• *{n}*: {h} घंटे बिना खाए (पानी पी सकते हैं)", f"• *{n}*: {h} ghante bina khaaye (paani pi sakte hain)")
                     for n, h in uniq]
            text = c.tr(ctx.lang, "Yes, fasting is needed for:", "हाँ, इनके लिए खाली पेट रहना ज़रूरी है:",
                        "Haan, inke liye fasting zaroori hai:") + "\n" + "\n".join(lines)
        return Reply(text, [c.talk_btn(ctx.lang)], intent=self.name)
