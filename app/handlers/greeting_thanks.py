from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.understanding.normalizer import normalize

THANKS = {"thanks", "thank you", "thank u", "thanku", "thnx", "thanx", "thx", "ty", "ok", "okk", "okay", "k", "done",
          "great", "nice", "theek hai",
          "achha", "accha", "shukriya", "dhanyavaad", "dhanyawad", "ok thanks", "ok thank you", "👍", "🙏",
          "धन्यवाद", "ठीक है", "शुक्रिया"}


@register
class GreetingThanks(IntentHandler):
    name = "greeting_thanks"
    cues = ("hi", "hii", "hello", "helo", "helloo", "hellow", "hlo", "hloo", "hey", "heyy", "hy", "hie",
            "namaste", "namaskar", "good morning", "good evening", "good afternoon", "gm",
            "how are you", "kaise ho", "kaise hain aap", "नमस्ते", "हेलो", "हाय", *THANKS)
    priority = 8
    whole_message = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        t = normalize(q.raw or ctx.text)
        out = R.thanks(ctx.lang) if t in {normalize(x) for x in THANKS} or not t.strip() else \
            R.greeting(ctx.report, ctx.lang)
        return Reply(out.text, out.buttons, intent=self.name)
