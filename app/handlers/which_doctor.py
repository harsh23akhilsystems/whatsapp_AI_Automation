from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.knowledge.kb_repository import get_kb


@register
class WhichDoctor(IntentHandler):
    name = "which_doctor"
    cues = ("kis doctor", "kaunse doctor", "kaun se doctor", "konse doctor", "which doctor", "what doctor",
            "which specialist", "specialist", "kisko dikhau", "kisko dikhaun", "kise dikhaun", "kahan dikhaun",
            "किस डॉक्टर", "कौन से डॉक्टर")
    priority = 60

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests) or [t for t in ctx.tests if t["status"] in ("high", "low")]
        kb = get_kb()
        seen: set[str] = set()
        lines: list[str] = []
        for t in sorted(tests, key=lambda t: c.SEVERITY_ORDER[t["severity"]]):
            kt = kb.test(t.get("code") or "")
            if kt and kt.doctor not in seen and len(lines) < 3:
                seen.add(kt.doctor)
                lines.append(f"• {c.display(t)} → *{kt.doctor}*")
        if not lines:
            text = c.tr(ctx.lang, "A *general physician* is the right first doctor for these results.",
                        "इन रिज़ल्ट के लिए पहले किसी *जनरल फ़िज़िशियन* को दिखाइए।",
                        "In results ke liye pehle kisi *general physician* ko dikhaiye.")
        else:
            head = c.tr(ctx.lang, "Start with a *general physician*. They may refer you on if needed:",
                        "शुरुआत किसी *जनरल फ़िज़िशियन* से करें, ज़रूरत हो तो वो आगे भेजेंगे:",
                        "Shuruaat kisi *general physician* se kijiye, zaroorat ho to woh aage refer karenge:")
            text = head + "\n" + "\n".join(lines)
        return Reply(text, [c.talk_btn(ctx.lang)], used_tests=[t["test"] for t in tests[:3]], intent=self.name)
