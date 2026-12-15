from __future__ import annotations

from app import alerts
from app.ai import answer as A
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.infra import office_hours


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
        text = A.msg_handoff(ctx.lang, already)
        events = ["handoff_request"]
        if not office_hours.is_open():
            hrs = office_hours.hours_text()
            text += A._t(ctx.lang, f"\n\nOur team is in from {hrs}, so they'll get back to you then.",
                         f"\n\nहमारी टीम {hrs} उपलब्ध रहती है, तब आपसे संपर्क करेगी।",
                         f"\n\nHamari team {hrs} available rehti hai, tab aapse contact karegi.")
            events.append("handoff_outside_hours")
        return Reply(text, intent=self.name, handoff=True, events=events)
