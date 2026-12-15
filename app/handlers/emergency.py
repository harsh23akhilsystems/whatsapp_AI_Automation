from __future__ import annotations

from app import alerts, audit
from app.ai import answer as A
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class Emergency(IntentHandler):
    """Also checked before understanding with the phase-1 emergency patterns (never depends on cues)."""
    name = "emergency"
    cues = ("chest pain", "seene mein dard", "seene me dard", "saans nahi", "saans nahi aa rahi", "can't breathe",
            "cannot breathe", "behosh", "unconscious", "fainted", "heart attack", "stroke", "बेहोश", "सीने में दर्द",
            "सांस नहीं")
    priority = 100

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        await alerts.alert("emergency", ctx.phone, reason="emergency words in a message")
        audit.log("emergency_detected", phone=ctx.phone, details={"source": "understanding"})
        return Reply(A.msg_emergency(ctx.lang), intent=self.name, events=["emergency"])
