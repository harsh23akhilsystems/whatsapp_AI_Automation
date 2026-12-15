from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class LabServices(IntentHandler):
    name = "lab_services"
    cues = ("timing", "timings", "time kya hai", "kab khulta", "kitne baje", "open", "opening", "closing",
            "home collection", "ghar se sample", "sample collection", "price", "rate", "cost", "charges", "kitne ka",
            "booking", "book", "appointment", "address", "location", "kahan hai", "bill", "invoice", "payment",
            "receipt", "समय", "घर से सैंपल", "बुकिंग", "पता", "कितने बजे", "बिल")
    priority = 40

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        out = R.lab_services(ctx.lang)
        return Reply(out.text, out.buttons, intent=self.name)
