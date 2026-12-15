from __future__ import annotations

from app.ai import answer as A
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class MedicineQuestion(IntentHandler):
    """Never names a medicine or dose; kindly sends the patient to their doctor."""
    name = "medicine_question"
    cues = ("kaunsi dawai", "kaun si dawai", "konsi dawai", "kaunsi dawa", "dawai lu", "dawa lu", "dawai le",
            "kaunsi goli", "goli lu", "which medicine", "which tablet", "what medicine", "medicine for",
            "tablet for", "dose", "dosage", "goli", "dawai", "dawa", "tablet", "medicine",
            "medicines", "capsule", "syrup", "injection", "supplement lu", "kitni goli", "दवा", "दवाई", "कौन सी दवा", "गोली")
    priority = 80

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        return Reply(A.msg_medicine_refusal(ctx.lang), intent=self.name, events=["medicine_question"],
                     escalation="doctor", escalation_reason="medication")
