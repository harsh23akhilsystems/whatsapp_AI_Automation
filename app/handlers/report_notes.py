from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class ReportNotes(IntentHandler):
    """"lab ne kya likha": comments and interpretations written in the reports (app/rag). Chosen by the small model, or by
    rag.answer.route before the normal flow; without the multi-report store it is an open question."""
    name = "report_notes"
    uses_llm = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        if ctx.extra.get("scope"):
            from app.rag.answer import notes
            return await notes(ctx)
        from app.handlers.registry import get
        return await get("open_question").handle(ctx, q)
