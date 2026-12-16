from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register

ARROW = {"up": "⬆️", "down": "⬇️", "same": "➡️"}


@register
class Trend(IntentHandler):
    name = "trend"
    cues = ("pichli report", "pichli baar", "last time", "last report", "previous report", "previous result", "previous value", "compare",
            "comparison", "improve", "improve hua", "better hua", "behtar", "badla", "change", "pehle se",
            "pichhli", "old report", "पिछली रिपोर्ट", "पिछली बार", "तुलना", "सुधार")
    priority = 55

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        if ctx.extra.get("scope"):  # all of the patient's reports, not only the last three
            from app.rag.answer import changes
            return await changes(ctx, q.tests)
        asked = c.tests_of(ctx, q.tests)
        pool = asked or ctx.tests
        with_prev = [t for t in pool if t.get("previous")]
        if not with_prev:
            text = c.tr(ctx.lang, "I don't have an earlier report of yours with these tests to compare with.",
                        "तुलना के लिए हमारे पास आपकी इन टेस्ट वाली पिछली रिपोर्ट नहीं है।",
                        "Compare karne ke liye hamare paas aapki in tests wali pichli report nahi hai.")
            return Reply(text, [R.btn(ctx.lang, "summary"), c.talk_btn(ctx.lang)], intent=self.name)
        if not asked:  # whole report: the changes that matter most first
            with_prev.sort(key=lambda t: (t["status"] == "normal", c.SEVERITY_ORDER[t["severity"]]))
        when = R.nice_date(with_prev[0]["previous"].get("date"))
        head = c.tr(ctx.lang, f"*Compared with your report of {when}:*", f"*{when} की रिपोर्ट से तुलना:*",
                    f"*{when} wali report se compare:*")
        lines = [head, ""] + [f"• {t['marker']} *{c.display(t)}:* {t['previous']['value']} → {t['value']} "
                              f"{t.get('unit', '')} {ARROW[t['previous']['trend']]}".rstrip() for t in with_prev[:8]]
        return Reply("\n".join(lines), c.followup_buttons(with_prev, ctx.lang),
                     used_tests=[t["test"] for t in with_prev[:8]], intent=self.name)
