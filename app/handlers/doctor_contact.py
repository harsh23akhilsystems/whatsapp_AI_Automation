from __future__ import annotations

import asyncio

from app.contacts.doctor_contact import direct_answer, get_patient_doctor_contact
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class DoctorContactRequest(IntentHandler):
    """"Doctor ka number batao": the assigned doctor's verified details, straight from the database.
    (Also answered before the report checks in answer._before_report, so it works at any time.)"""
    name = "doctor_contact"
    cues = ("doctor number", "doctor ka number", "doctor ka no", "doctor no", "doctor mobile", "doctor ka mobile",
            "doctor phone", "doctor ka phone", "doctor contact", "doctor ka contact", "doctor details",
            "doctor ki details", "doctor ka naam", "doctor ka name", "doctor name", "doctors number",
            "doctors mobile", "doctors contact", "doctors name", "my doctor s", "dr mobile", "dr number", "dr no",
            "dr ka number", "dr phone", "dr contact", "contact my doctor", "contact doctor", "call my doctor",
            "reach my doctor", "doctor se baat", "doctor se baat karni hai", "doctor se kaise", "who is my doctor",
            "kaun hai mera doctor", "mera doctor kaun", "doctor address", "doctors address", "doctor adress", "doctors adress",
            "doctor ka address", "dr address", "hospital address", "hospital ka address",
            "hospital ka pata", "clinic address", "clinic ka address", "hospital kahan", "clinic kahan",
            "डॉक्टर का नंबर", "डॉक्टर का मोबाइल", "डॉक्टर का नाम", "डॉक्टर का फोन", "डॉक्टर से बात",
            "अस्पताल का पता", "डॉक्टर की जानकारी", "डॉक्टर का संपर्क")
    priority = 95

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        rid = ctx.report.get("report_id") if ctx.report else None
        c = await asyncio.to_thread(get_patient_doctor_contact, ctx.phone, rid)
        return Reply(direct_answer(c, ctx.lang), intent=self.name,
                     events=[f"doctor_contact:{c.source}"] + ([f"doctor_missing:{','.join(c.missing)}"] if c.missing else []))
