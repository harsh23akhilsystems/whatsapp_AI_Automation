from __future__ import annotations

from app import alerts
from app.ai import answer as A
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class TalkToHuman(IntentHandler):
    """Alerts staff. Does NOT pause the bot: it keeps answering until a staff member takes over."""
    name = "talk_to_human"
    cues = ("talk to the lab", "talk to lab", "lab se baat", "lab se baat karni hai", "talk to human",
            "talk to someone", "real person", "talk to a person", "call me", "mujhe call karo", "call karo", "insaan se baat", "human", "agent",
            "customer care", "lab ko call", "staff se baat", "लैब से बात", "बात करनी है")
    priority = 90

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        already = A.handoff_open(ctx.phone)
        await alerts.alert("human", ctx.phone, reason="patient asked for the lab team")
        return Reply(A.msg_handoff(ctx.lang, already), intent=self.name, handoff=True, events=["handoff_request"])
