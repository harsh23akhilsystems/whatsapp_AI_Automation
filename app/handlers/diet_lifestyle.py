from __future__ import annotations

from app.domain.models import Question, Reply, TurnContext
from app.handlers import _llm
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.understanding.normalizer import normalize
from app.understanding.understanding_service import PRONOUNS


@register
class DietLifestyle(IntentHandler):
    """Tips from the reviewed knowledge base, chosen by the patient's own out-of-range results."""
    name = "diet_lifestyle"
    cues = ("diet", "diet tips", "kya khana", "kya khaana", "kya khayein", "kya khaun", "kya avoid", "avoid karu",
            "avoid karun", "parhez", "parhej", "what to eat", "what should i eat", "food", "foods", "exercise",
            "lifestyle", "kaise kam kare", "kaise kam karu", "kaise badhaye", "kaise badhaun", "improve kaise",
            "how to reduce", "how to increase", "how to improve", "kya karu", "kya karna chahiye", "khaana",
            "परहेज़", "क्या खाएँ", "क्या खाना", "कैसे कम करें")
    priority = 55
    uses_llm = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        all_bad = [t for t in ctx.tests if t["status"] in ("high", "low")]
        if q.arg == "specific":  # "can I eat mango?", "what should I not eat": answer exactly that
            gen = await _llm.generate(ctx, q.raw or ctx.text, focus=c.tests_of(ctx, q.tests) or all_bad[:4], intent=self.name)
            if gen and gen.text:
                return gen
        tests = c.tests_of(ctx, q.tests) or all_bad
        first = {t.get("group", "") for t in tests}
        if q.from_context and not set(normalize(q.raw, roman=True).split()) & PRONOUNS:
            tests = tests + [t for t in all_bad if t not in tests]  # "what should I eat?": not only the last test
        bad = [t for t in tests if t["status"] in ("high", "low")]
        blocks: list[str] = []
        seen: set[str] = set()
        for t in sorted(bad, key=lambda t: (t.get("group", "") not in first, c.SEVERITY_ORDER[t["severity"]])):
            g = t.get("group", "")
            if g in seen or len(blocks) >= 2:
                continue
            seen.add(g)
            same = [x for x in bad if x.get("group") == g]
            ts = c.tips(same, ctx.lang)
            if ts:
                head = c.tr(ctx.lang, f"*For your {c.label(same, ctx.lang)}:*", f"*आपके {c.label(same, ctx.lang)} के लिए:*",
                            f"*Aapke {c.label(same, ctx.lang)} ke liye:*")
                blocks.append(head + "\n" + "\n".join(f"• {x}" for x in ts))
        if not blocks:
            text = c.tr(ctx.lang, "Your results don't need any special diet 👍 Keep eating balanced home food and stay active.",
                        "आपके रिज़ल्ट के लिए किसी खास डाइट की ज़रूरत नहीं 👍 संतुलित घर का खाना और रोज़ की एक्टिविटी जारी रखें।",
                        "Aapke results ke liye koi special diet zaroori nahi 👍 Ghar ka balanced khana aur roz ki activity jaari rakhiye.")
            return Reply(text, [c.talk_btn(ctx.lang)], intent=self.name)
        return Reply("\n\n".join(blocks), [c.talk_btn(ctx.lang)], used_tests=[t["test"] for t in bad], intent=self.name)
