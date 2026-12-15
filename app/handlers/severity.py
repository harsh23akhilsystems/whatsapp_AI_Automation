from __future__ import annotations

from app.ai import alerts_bridge as AB
from app.domain.models import Question, Reply, TurnContext
from app.handlers import common as c
from app.handlers.base import IntentHandler
from app.handlers.registry import register


@register
class Severity(IntentHandler):
    name = "severity"
    cues = ("dangerous", "danger", "serious", "khatarnak", "khatra", "tension", "tension wali", "chinta",
            "worry", "worried", "should i worry", "ghabrane", "ghabraane", "bad hai", "bura hai", "darr", "dar lag",
            "is it bad", "how bad", "risk", "खतरनाक", "चिंता", "घबराने")
    priority = 50

    async def handle(self, ctx: TurnContext, q: Question) -> Reply:
        tests = c.tests_of(ctx, q.tests) or ctx.tests
        bad = [t for t in tests if t["status"] in ("high", "low")]
        w = c.worst(bad)
        if not w:
            text = c.tr(ctx.lang, "No need to worry: these results are in the normal range 🟢",
                        "चिंता की कोई बात नहीं: ये रिज़ल्ट नॉर्मल रेंज में हैं 🟢",
                        "Tension ki koi baat nahi: yeh results normal range mein hain 🟢")
        elif w["severity"] == "critical":
            text = c.tr(ctx.lang, "One result is far outside the normal range. Please don't panic, but do speak to a doctor *today*. Our lab team will also call you.",
                        "एक रिज़ल्ट नॉर्मल रेंज से काफ़ी बाहर है। घबराइए मत, लेकिन *आज ही* डॉक्टर से बात करें। हमारी लैब टीम भी आपको कॉल करेगी।",
                        "Ek result normal range se kaafi bahar hai. Ghabraiye mat, lekin *aaj hi* doctor se baat kijiye. Hamari lab team bhi aapko call karegi.")
        elif w["severity"] == "moderate":
            text = c.tr(ctx.lang, "It's not an emergency, but some results are clearly outside the range, so please see your doctor soon. Most of these improve with treatment and lifestyle changes.",
                        "यह इमरजेंसी नहीं है, लेकिन कुछ रिज़ल्ट रेंज से साफ़ बाहर हैं, इसलिए जल्द डॉक्टर को दिखाइए। ज़्यादातर इलाज और जीवनशैली बदलाव से ठीक हो जाते हैं।",
                        "Ghabrane wali emergency nahi hai, lekin kuch results range se saaf bahar hain, isliye doctor ko jald dikhaiye. Zyadatar treatment aur lifestyle badlav se theek ho jaate hain.")
        else:
            text = c.tr(ctx.lang, "Nothing to worry about much: the out-of-range results are only slightly off. Show them at your next doctor visit.",
                        "ज़्यादा चिंता की बात नहीं: जो रिज़ल्ट बाहर हैं वो बस थोड़ा सा बाहर हैं। अगली डॉक्टर विज़िट पर दिखा दीजिए।",
                        "Zyada tension ki baat nahi: jo results bahar hain woh bas thoda sa bahar hain. Agli doctor visit par dikha dijiye.")
        if bad:
            text += "\n\n" + "\n".join(c.value_line(t, ctx.lang, marker=True)
                                       for t in sorted(bad, key=lambda t: c.SEVERITY_ORDER[t["severity"]])[:4])
        await AB.alert_if_critical(ctx, bad)
        return Reply(text, c.followup_buttons(bad, ctx.lang) if bad else [c.talk_btn(ctx.lang)],
                     used_tests=[t["test"] for t in bad[:4]], intent=self.name)
