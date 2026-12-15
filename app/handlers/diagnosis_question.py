from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import _llm
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class DiagnosisQuestion(IntentHandler):
    """"Do I have diabetes?": explain what the values suggest in general terms; the doctor confirms."""
    name = "diagnosis_question"
    cues = ("kya mujhe", "mujhe diabetes", "mujhe sugar", "mujhe thyroid", "do i have", "am i diabetic",
            "am i", "is it diabetes", "kya ye diabetes", "kya mujhe koi bimari", "bimari", "disease", "beemari",
            "क्या मुझे", "बीमारी")
    priority = 70
    uses_llm = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests)[:4]
        gen = await _llm.generate(ctx, q.raw, focus=tests, intent=self.name,
                                  task="Do not diagnose. Explain in general terms what these values usually "
                                       "suggest, and say clearly that only a doctor can confirm it.")
        if gen and gen.text:
            gen.buttons = c.followup_buttons(tests, ctx.lang) if tests else [c.talk_btn(ctx.lang)]
            return gen
        lines = "\n".join(c.value_line(t, ctx.lang, marker=True) for t in tests)
        tail = c.tr(ctx.lang, "Only a doctor can confirm a diagnosis from these results. Please show them this report.",
                    "इन रिज़ल्ट से बीमारी की पुष्टि सिर्फ़ डॉक्टर कर सकते हैं। कृपया उन्हें यह रिपोर्ट दिखाइए।",
                    "In results se bimari ka confirm sirf doctor kar sakte hain. Please unhe yeh report dikhaiye.")
        return Reply(f"{lines}\n\n{tail}".strip(), [c.talk_btn(ctx.lang)], intent=self.name, events=["fallback_kb"])
