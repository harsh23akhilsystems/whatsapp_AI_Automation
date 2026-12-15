from __future__ import annotations

from app.ai import alerts_bridge as AB
from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers import _llm
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.knowledge.kb_repository import get_kb


def kb_fallback(tests: list[dict], lang: str) -> str:
    """When the AI is unavailable: the lab-approved one-liner + tips (English meaning, localised tips)."""
    kt = get_kb().test(tests[0].get("code") or "") if tests else None
    parts = [kt.measures] if kt and lang == "en" else []
    tb = c.tips_block(tests, lang)
    nudge = c.doctor_nudge(tests, lang)
    return "\n\n".join(p for p in (*parts, tb, nudge) if p)


@register
class TestInfo(IntentHandler):
    """A test named without a specific question ("vitamin d ka btao", a tap on a test): value card by
    code + a short explanation and one tip by the AI (fallback: knowledge-base text)."""
    name = "test_info"
    needs_tests = True
    uses_llm = True
    task = ("Explain in 2-4 short lines what this test measures and what this result means, then ONE "
            "practical tip for this test.")

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests)[:3]
        if not tests:
            from app.handlers.registry import get
            return await get("open_question" if self.name == "explain_test" else "clarify").handle(ctx, q)
        cards = "\n\n".join(R.test_card(t, ctx.lang) for t in tests)
        await AB.alert_if_critical(ctx, tests)
        gen = await _llm.generate(ctx, q.raw or f"Explain my {tests[0]['test']} result.", focus=tests, cards=True,
                                  intent=self.name, task=self.task)
        if gen and gen.text and gen.escalation_reason == "medication":
            return gen
        body = gen.text if gen and gen.text else kb_fallback(tests, ctx.lang)
        events = (gen.events if gen else []) + ([] if gen and gen.text else ["fallback_kb"])
        w = c.worst(tests)
        if gen and gen.text and w and w["severity"] in ("critical", "moderate"):
            body += "\n\n" + c.doctor_nudge(tests, ctx.lang)  # code decides urgency, not the AI
            events.append("critical_nudge" if w["severity"] == "critical" else "doctor_nudge")
        return Reply(f"{cards}\n\n{body}".strip(), c.followup_buttons(tests, ctx.lang),
                     used_tests=[t["test"] for t in tests], events=events, intent=self.name,
                     from_llm=bool(gen and gen.text), escalation=gen.escalation if gen else "none",
                     escalation_reason=gen.escalation_reason if gen else "none")
