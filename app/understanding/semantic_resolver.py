"""Layer 3: meaning-level match when no test name is written ("body mein salt kitna hai",
"haddiyon ke liye", "dil ki report"). Concept words + TF-IDF over the KB's plain-language
descriptions. (Lexical semantics, no external embedding service: zero cost, no data leaves the server.)"""
from __future__ import annotations

import math
import re
from collections import Counter

from app.domain.models import Match
from app.knowledge.kb_repository import YamlKnowledgeBase
from app.understanding.normalizer import normalize
from app.understanding.test_index import TestIndex

CONCEPTS: dict[str, list[str]] = {
    "group:electrolytes": ["salt", "salts", "namak", "electrolyte", "नमक", "sodium potassium"],
    "group:lipid": ["heart", "dil", "fat", "charbi", "chikanai", "दिल", "heart health", "blockage"],
    "group:diabetes": ["meetha", "sweet", "sugar", "insulin"],
    "group:liver": ["jaundice", "piliya", "peeliya", "alcohol", "sharab", "fatty"],
    "group:kidney": ["urine", "peshab", "पेशाब", "stone", "pathri", "filter", "gout"],
    "group:blood": ["weakness", "kamzori", "chakkar", "anemia", "anaemia", "pale", "khoon"],
    "group:thyroid": ["weight gain", "wazan", "gala", "neck", "hormone", "hormones"],
    "group:vitamins": ["sunlight", "dhoop", "bones", "haddi", "haddiyon", "bone", "हड्डी", "joint pain"],
    "group:inflammation": ["infection", "fever", "bukhar", "sujan", "inflammation"],
}
THRESHOLD = 0.34
_WORD = re.compile(r"[a-zऀ-ॿ]+")
STOP = set("""a an the of to in on for and or is are was be my me i you your it this that these those with
from at by as do does did can could should will would what which how why when show tell about please report
results result test tests hai hain ka ki ke ko se me mein mera meri mere kya ye yeh wo aur bhi to na nahi
kitna batao dikhao""".split())


def _vec(words: list[str], idf: dict[str, float]) -> dict[str, float]:
    c = Counter(w for w in words if w in idf)
    v = {w: n * idf[w] for w, n in c.items()}
    norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
    return {w: x / norm for w, x in v.items()}


def resolve(text: str, idx: TestIndex, kb: YamlKnowledgeBase) -> list[Match]:
    docs: dict[str, list[str]] = {}
    for key in idx.group_tests:
        words = [w for c in CONCEPTS.get(f"group:{key}", []) for w in _WORD.findall(normalize(c))] * 2
        for name in idx.group_tests[key]:
            code = kb.code_for(name)
            kt = kb.test(code) if code else None
            if kt:
                words += _WORD.findall(normalize(kt.measures))
        docs[f"group:{key}"] = words
    if not docs:
        return []
    n = len(docs)
    df = Counter(w for words in docs.values() for w in set(words))
    idf = {w: math.log((1 + n) / (1 + d)) + 1 for w, d in df.items()}
    q = _vec([w for w in _WORD.findall(normalize(text)) if w not in STOP], idf)
    if not q:
        return []
    scored = sorted(((sum(q.get(w, 0) * x for w, x in _vec(words, idf).items()), target)
                     for target, words in docs.items()), reverse=True)
    score, target = scored[0]
    return [Match(target, round(score, 2), "semantic")] if score >= THRESHOLD else []
