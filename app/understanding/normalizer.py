"""Text normalisation for matching: lowercase, no punctuation/hyphens, repeated letters collapsed,
common chat spellings unified, Devanagari transliterated to Roman (both forms are matched)."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_PUNCT = re.compile(r"[^\wऀ-ॿ\s]+")
_REPEAT3 = re.compile(r"([^\W\d_])\1{2,}")
_SPACES = re.compile(r"\s+")

# chat spellings -> one form (only words that cannot be test names)
_WORDS = {
    "h": "hai", "hy": "hai", "hain": "hai", "he": "hai", "hn": "hai", "ha": "hai", "haii": "hai",
    "ktna": "kitna", "kitni": "kitna", "kitne": "kitna", "kitana": "kitna", "kitnaa": "kitna",
    "btao": "batao", "bta": "batao", "bata": "batao", "bataiye": "batao", "batado": "batao", "btaiye": "batao",
    "btado": "batao", "bataye": "batao", "batayein": "batao", "btaye": "batao",
    "kya": "kya", "kyaa": "kya", "kia": "kya", "kyu": "kyun", "kyon": "kyun", "kiyu": "kyun", "kyo": "kyun",
    "kese": "kaise", "kaisa": "kaise", "kaisi": "kaise", "kesa": "kaise", "kaese": "kaise",
    "nhi": "nahi", "nai": "nahi", "nahin": "nahi", "nahee": "nahi", "thik": "theek", "thick": "theek",
    "pls": "please", "plz": "please", "plss": "please", "u": "you", "ur": "your", "r": "are",
    "mera": "mera", "meri": "mera", "mere": "mera", "mra": "mera", "mri": "mera", "mujhe": "mujhe", "muje": "mujhe",
    "wala": "wala", "wale": "wala", "wali": "wala", "hoga": "hoga", "hona": "hona", "chahiye": "chahiye",
    "chaiye": "chahiye", "chahie": "chahiye", "chahiya": "chahiye", "jyada": "zyada", "jada": "zyada",
    "zada": "zyada", "jaada": "zyada", "zyda": "zyada", "kam": "kam", "km": "kam",
    "dikhau": "dikhaun", "dikhaun": "dikhaun", "dikhana": "dikhaun", "dikhau?": "dikhaun",
}

_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ए": "e", "ऐ": "ai", "ओ": "o", "औ": "au",
           "ऋ": "ri"}
_SIGNS = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "े": "e", "ै": "ai", "ो": "o", "ौ": "au", "ृ": "ri",
          "ॉ": "o", "ॅ": "e"}
_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh", "ञ": "n",
         "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh", "न": "n",
         "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "sh",
         "ष": "sh", "स": "s", "ह": "h", "क़": "q", "ख़": "kh", "ग़": "g", "ज़": "z", "ड़": "d", "ढ़": "rh", "फ़": "f"}


def transliterate(text: str) -> str:
    """Rough Devanagari -> Roman (enough for matching शुगर -> shugar, थायराइड -> thaayraid)."""
    out: list[str] = []
    chars = list(unicodedata.normalize("NFC", text))
    for i, ch in enumerate(chars):
        nxt = chars[i + 1] if i + 1 < len(chars) else ""
        if ch in _CONS:
            out.append(_CONS[ch])
            if nxt not in _SIGNS and nxt != "्" and nxt and "ऀ" <= nxt <= "ॿ" and nxt not in "ंँः":
                out.append("a")
        elif ch in _SIGNS:
            out.append(_SIGNS[ch])
        elif ch in _VOWELS:
            out.append(_VOWELS[ch])
        elif ch in "ंँ":
            out.append("n")
        elif ch in "्ः़":
            continue
        else:
            out.append(ch)
    return "".join(out)


@lru_cache(maxsize=8192)
def normalize(text: str, *, roman: bool = False) -> str:
    t = unicodedata.normalize("NFKC", text or "").lower()
    if roman:
        t = transliterate(t)
    t = _PUNCT.sub(" ", t.replace("_", " "))
    t = _REPEAT3.sub(r"\1", t)
    words = [_WORDS.get(w, w) for w in t.split()]
    return _SPACES.sub(" ", " ".join(words)).strip()


def tokens(text: str) -> list[str]:
    return normalize(text).split()


def has_devanagari(text: str) -> bool:
    return bool(re.search(r"[ऀ-ॿ]", text or ""))
