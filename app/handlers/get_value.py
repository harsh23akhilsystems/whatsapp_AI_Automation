from __future__ import annotations

from app.ai import alerts_bridge as AB
from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class GetValue(IntentHandler):
    """Fast path: the value straight from the report, no AI."""
    name = "get_value"
    cues = ("kitna", "kitna hai", "kitni hai", "value", "level", "how much", "what is my", "whats my", "my value",
            "कितना", "कितनी", "वैल्यू", "लेवल")
    priority = 34
    needs_tests = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests)
        if not tests:
            from app.handlers.registry import get
            return await get("clarify").handle(ctx, q)
        if len(tests) == 1:
            t = tests[0]
            unit = f" {t['unit']}" if t.get("unit") else ""
            rp = c.range_phrase(t, ctx.lang)
            sw = c.status_word(t, ctx.lang)
            head = c.tr(ctx.lang, f"Your *{c.display(t)}* is *{t['value']}{unit}* {t['marker']} ({sw}",
                        f"आपका *{c.display(t)}* *{t['value']}{unit}* है {t['marker']} ({sw}",
                        f"Aapka *{c.display(t)}* *{t['value']}{unit}* hai {t['marker']} ({sw}")
            text = head + (f"; {rp})" if rp else ")")
        else:
            text = "\n".join(c.value_line(t, ctx.lang, marker=True) for t in tests)
        nudge = c.doctor_nudge(tests, ctx.lang)
        if nudge:
            text += "\n\n" + nudge
        await AB.alert_if_critical(ctx, tests)
        return Reply(text, c.followup_buttons(tests, ctx.lang), used_tests=[t["test"] for t in tests], intent=self.name)
