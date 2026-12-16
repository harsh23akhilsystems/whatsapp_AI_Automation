from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.privacy import erase


@register
class EraseRequest(IntentHandler):
    """A deletion request the patterns in privacy/erase.py missed (typos). Only asks: "Yes, delete" does it."""
    name = "erase_request"

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        text, buttons = erase.confirm_prompt(ctx.lang)
        return Reply(text, buttons, intent=self.name, events=["erase_requested"])
