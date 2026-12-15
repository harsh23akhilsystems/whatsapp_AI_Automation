from __future__ import annotations

from app.ai import replies as R
from app.domain.models import Question, Reply, TurnContext
from app.handlers.base import IntentHandler
from app.handlers.common import tr
from app.handlers.registry import register


@register
class OffTopic(IntentHandler):
    name = "off_topic"
    cues = ("cricket", "match", "ipl", "movie", "film", "song", "gaana", "joke", "weather", "mausam", "politics",
            "election", "news", "recipe", "game", "who are you", "tum kaun ho", "love you", "girlfriend",
            "boyfriend", "shayari", "stock", "share market", "bitcoin")
    priority = 12

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        text = tr(ctx.lang, "Haha, that one's outside my lane 🙂 I'm here to help you understand your report.",
                  "यह मेरे दायरे से बाहर है 🙂 मैं आपकी रिपोर्ट समझने में मदद के लिए हूँ।",
                  "Haha, yeh mere bas ki baat nahi 🙂 Main aapki report samjhane ke liye hoon.")
        return Reply(text, [R.btn(ctx.lang, "summary"), R.btn(ctx.lang, "out_of_range"), R.btn(ctx.lang, "talk_lab")],
                     intent=self.name)
