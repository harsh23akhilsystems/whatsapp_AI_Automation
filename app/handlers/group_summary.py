from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.knowledge.kb_repository import get_kb


@register
class GroupSummary(IntentHandler):
    name = "group_summary"
    cues = ("report batao", "sab batao", "saare batao", "sab tests", "all of them", "poora", "puri report",
            "profile", "panel", "wale tests", "wale test", "report dikhao")
    priority = 30
    needs_tests = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests)
        if not tests:
            from app.handlers.registry import get
            return await get("list_tests").handle(ctx, q)
        g = get_kb().group(q.group or c.group_of(tests))
        lbl = g.label.get(ctx.lang, g.label["en"]) if g else c.label(tests, ctx.lang)
        bad = [t for t in tests if t["status"] in ("high", "low")]
        head = c.tr(ctx.lang, f"*Your {lbl} tests* ({len(tests)})", f"*आपके {lbl} टेस्ट* ({len(tests)})",
                    f"*Aapke {lbl} tests* ({len(tests)})")
        lines = [head, "", *(c.value_line(t, ctx.lang, marker=True) for t in tests)]
        if bad:
            nudge = c.doctor_nudge(bad, ctx.lang)
            lines += ["", c.tr(ctx.lang, f"{len(bad)} of these are outside the normal range.",
                               f"इनमें से {len(bad)} नॉर्मल रेंज से बाहर हैं।",
                               f"Inmein se {len(bad)} normal range se bahar hain.") + (f" {nudge}" if nudge else "")]
        else:
            lines += ["", c.tr(ctx.lang, "All of these are normal 👍", "ये सभी नॉर्मल हैं 👍", "Yeh sab normal hain 👍")]
        return Reply("\n".join(lines), c.followup_buttons(tests, ctx.lang), used_tests=[t["test"] for t in tests],
                     intent=self.name)
