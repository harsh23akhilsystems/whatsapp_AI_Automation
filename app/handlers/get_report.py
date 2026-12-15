from __future__ import annotations

import asyncio

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.common import tr
from app.handlers.registry import register
from app.whatsapp.client import pdf_already_sent


@register
class GetReport(IntentHandler):
    name = "get_report"
    cues = ("get my report", "send my report", "send report", "report bhejo", "report send karo", "pdf bhejo",
            "report dobara bhejo", "resend report", "report chahiye", "मेरी रिपोर्ट", "रिपोर्ट भेजो")
    priority = 44

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        if await asyncio.to_thread(pdf_already_sent, ctx.phone, ctx.report["report_id"]):
            msg = tr(ctx.lang, "Your report is already in this chat above 👆", "आपकी रिपोर्ट इसी चैट में ऊपर है 👆",
                     "Aapki report isi chat mein upar hai 👆")
            return Reply(msg, [R.btn(ctx.lang, "summary"), R.btn(ctx.lang, "talk_lab")], intent=self.name)
        return Reply("", intent=self.name, send_pdf=ctx.report["report_id"])
