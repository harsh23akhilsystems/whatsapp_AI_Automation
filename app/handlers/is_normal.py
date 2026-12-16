from __future__ import annotations

from app.ai import alerts_bridge as AB
from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register
from app.understanding.normalizer import normalize


def headline(tests: list[dict], q: Question, lang: str) -> str:
    st = c.overall_status(tests)
    w = c.worst(tests) or tests[0]
    lbl = c.label(tests, lang)
    asked = set(normalize(q.raw, roman=True).split())
    mild = all(t["severity"] in ("mild", "normal", "unknown") for t in tests if t["status"] in ("high", "low"))
    if st in ("high", "low"):
        word = c.status_word({"status": st}, lang)
        word = c.tr(lang, f"slightly {word}", f"थोड़ा {word}", f"thoda {word}") if mild else word
        yes = st in asked or ("normal" not in asked and st != "normal")
        pre = c.tr(lang, "Yes, your " if yes and st in asked else "Your ",
                   "हाँ, आपका " if yes and st in asked else "आपका ",
                   "Haan, aapka " if yes and st in asked else "Aapka ")
        if "normal" in asked:
            pre = c.tr(lang, "Not quite. Your ", "पूरी तरह नहीं। आपका ", "Nahi, aapka ")
        return c.tr(lang, f"{pre}{lbl} is *{word}* {w['marker']}", f"{pre}{lbl} *{word}* है {w['marker']}",
                    f"{pre}{lbl} *{word}* hai {w['marker']}")
    if st == "normal":
        return c.tr(lang, f"Good news: your {lbl} is *normal* 🟢", f"अच्छी खबर: आपका {lbl} *नॉर्मल* है 🟢",
                    f"Achhi khabar: aapka {lbl} *normal* hai 🟢")
    return c.tr(lang, f"Here is your {lbl}:", f"आपका {lbl}:", f"Aapka {lbl}:")


def related_line(ctx: TurnContext, tests: list[dict], lang: str) -> str:
    others = c.others_in_group(ctx, tests)
    nudge = c.doctor_nudge(tests + others, lang)
    if not others:
        return nudge
    names = c.names_joined([c.display(t) for t in others[:2]], lang)
    word = c.status_word(c.worst(others) or others[0], lang)
    also = c.tr(lang, f"{names} {'is' if len(others[:2]) == 1 else 'are'} also {word}",
                f"{names} भी {word} हैं", f"{names} bhi {word} hain")
    if nudge:
        return c.tr(lang, f"{also}, so {nudge[0].lower() + nudge[1:]}", f"{also}, इसलिए {nudge}",
                    f"{also}, isliye {nudge[0].lower() + nudge[1:]}")
    return also + "."


@register
class IsNormal(IntentHandler):
    name = "is_normal"
    cues = ("normal hai", "normal h", "is it normal", "is my", "high hai", "low hai", "high ya low", "high or low",
            "badha hua", "kam hai", "zyada hai", "theek hai kya", "theek hai", "thik hai", "sahi hai", "ok hai", "fine hai", "is it ok",
            "is it high", "is it low", "good", "achha hai", "accha hai", "bad", "kaisa hai", "kaise hai", "kaisi hai", "how is my", "control mein", "under control",
            "नॉर्मल है", "ठीक है", "ज़्यादा है", "कम है", "बढ़ा हुआ")
    priority = 35
    needs_tests = True

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests)
        if not tests:
            from app.handlers.registry import get
            return await get("report_overview").handle(ctx, q)
        parts = [headline(tests, q, ctx.lang), "\n".join(c.value_line(t, ctx.lang) for t in tests)]
        rel = related_line(ctx, tests, ctx.lang)
        if rel:
            parts.append(rel)
        tb = c.tips_block(tests, ctx.lang)
        if tb:
            parts.append(tb)
        await AB.alert_if_critical(ctx, tests)
        return Reply("\n\n".join(parts), c.followup_buttons(tests, ctx.lang, diet=not tb), used_tests=[t["test"] for t in tests],
                     intent=self.name)
