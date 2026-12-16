"""Did the rules read the WHOLE message, or only one keyword of it?

"summary" and "2 year summary of my kidney" share a keyword but not an answer. `unread` returns the words that
are neither a matched cue, a test name nor filler; if any are left, the small model reads the full sentence."""
from __future__ import annotations

import re

from app.domain.models import Match
from app.understanding.intents import IntentHit
from app.understanding.normalizer import normalize

_FILLER = """
a an the is are am was were be been being do does did has have had i me my mine myself you your we our it its this that these
those there here of in on at to for from with by as and or also but so then than if any some all can could would will
shall should may might please tell show give send get see want need know let say check explain about what whats which
how much many when who hi hello hii hey ok okay sir madam mam ji bhai bro dear thanks thank now just only still too
very really right exactly actually again more out up m s t re ve ll don im sure
report reports test tests result results value values level levels reading number range ranges lab blood medical health
high low normal higher lower increased decreased up down good bad fine abnormal positive negative
kya kyun kaise kitna kitni kab kahan kaun kaunsa konsa kis kisi mera mujhe main mai hum hume humko hamara aap aapka aapki
aapke aapko tum tumhara hai hoon hun ho tha thi the hoga hona hua hui hue raha rahi rahe rha rhi gaya gayi ka ki ke ko
se mein me par pe aur ya bhi to toh na nahi hi ab abhi yeh ye woh wo is iska iski isko isme ismein isse uska uski usko us
sab saare sare sara saari kuch koi batao batana bataiye dikhao dikhaiye dikhaun dekho dekhna do dijiye dena de karo kare
karein karna kar karke liye wala zyada kam theek sahi accha acha achha thoda bahut matlab mtlb chahiye please zara jara
list done mean means meaning take taken needed talk baat compare better hota hoti hote hone badha badhi badhne badhta
ghata lu lun loon jau jaun jao paas aana aaya aayi aaye karwau karwaun karwana convert ideal problem for
samjhao samjhaiye samjha samjhana samajh btana bolo janna jaanna sakte sakta sakti
""".split()
_HINDI = "है हैं हूँ था थी का की के को से में पर और या भी तो ना नहीं यह ये वह वो मेरा मेरी मेरे मुझे क्या क्यों कैसे कितना कितनी कितने कब " \
         "बताओ बताइए दिखाओ कृपया टेस्ट रिपोर्ट रिज़ल्ट ज़्यादा कम ठीक सब सभी कुछ हुआ हुई कर करें लिए चाहिए इस इसका आप आपकी"
FILLER = {normalize(w, roman=True) for w in (*_FILLER, *_HINDI.split())}
# words a handler reads by itself, beyond its cues
READ_BY = {"report_overview": set("short brief quick small chhota chhoti detail details detailed full complete long poora "
                                  "poori min mins minute minutes year years month months saal mahine history "
                                  "past old yearly overall summary".split())}
_NUMBER = re.compile(r"\d+([.,]\d+)?")


def unread(text: str, hits: list[IntentHit], matches: list[Match], cue_words: frozenset[str] = frozenset()) -> list[str]:
    """`cue_words`: every word the matched question type knows ("home collection" + "timings")."""
    known = FILLER | cue_words
    for h in hits:
        known |= set(normalize(h.cue, roman=True).split())
    if hits:
        known |= READ_BY.get(hits[0].name, set())
    for m in matches:
        known |= set(normalize(m.span, roman=True).split())
        known |= set(normalize(m.target.partition(":")[2], roman=True).split())
    words = normalize(text, roman=True).split()
    left = [w for w in words if len(w) > 1 and w not in known and not _NUMBER.fullmatch(w)]
    if not left or not hits:
        return left
    from rapidfuzz import fuzz  # a typo of a word that was matched ("sumary") is not new information
    long_cues = [w for h in hits for w in h.cue.split() if len(w) >= 4]
    return [w for w in left if not any(fuzz.ratio(w, c) >= 80 for c in long_cues)]


def same_question(a: str, b: str) -> bool:
    """The same words apart from filler ("see summary" / "summary please")."""
    x, y = ({w for w in normalize(t, roman=True).split() if w not in FILLER} for t in (a, b))
    return normalize(a, roman=True) == normalize(b, roman=True) or (bool(x) and x == y)
