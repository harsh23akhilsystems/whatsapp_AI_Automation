from __future__ import annotations

from app.ai import answer as A
from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers import _llm
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class OpenQuestion(IntentHandler):
    """Anything else: the AI over the structured values only. If the AI is down: a safe fallback."""
    name = "open_question"
    uses_llm = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        focus = [t for t in (ctx.test(n) for n in q.tests) if t]
        gen = await _llm.generate(ctx, q.raw or ctx.text, focus=focus, intent=self.name)
        if gen and gen.text:
            if gen.source == "none" or not gen.used_tests:
                gen.buttons = [R.btn(ctx.lang, "summary"), R.btn(ctx.lang, "out_of_range"), R.btn(ctx.lang, "talk_lab")]
            return gen
        events = gen.events if gen else ["llm_error"]
        grounded = A.grounded_fallback(q.raw or ctx.text, ctx.tests, ctx.lang)
        if grounded:
            return Reply(grounded, [R.btn(ctx.lang, "summary"), R.btn(ctx.lang, "talk_lab")], intent=self.name,
                         events=events + ["fallback_grounded"], escalation="doctor", escalation_reason="ai_unavailable")
        out = R.fallback(ctx.lang)
        return Reply(out.text, out.buttons, intent=self.name, events=events, escalation="doctor",
                     escalation_reason="ai_unavailable")
