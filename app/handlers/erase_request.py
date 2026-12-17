from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.privacy import erase


@register
class EraseRequest(IntentHandler):
    """A deletion request the patterns in privacy/erase.py missed (typos). Patients can only read: nothing is deleted."""
    name = "erase_request"

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        return Reply(erase.read_only_reply(ctx.lang), [R.btn(ctx.lang, "talk_lab")], intent=self.name, events=["erase_refused"])
