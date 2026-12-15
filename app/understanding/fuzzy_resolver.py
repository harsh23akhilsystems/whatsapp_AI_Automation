"""Layer 2: typos ("cholestrol", "trigliceride", "hemoglobn") via rapidfuzz on words not matched yet."""
from __future__ import annotations

from rapidfuzz import fuzz, process

from app.domain.models import Match
from app.understanding.normalizer import normalize
from app.understanding.test_index import TestIndex

CUTOFF = 84
MIN_CHARS = 5
STOP = {"kitna", "normal", "batao", "report", "value", "level", "high", "range", "hona", "chahiye", "theek",
        "kaise", "mera", "please", "what", "which", "about", "explain", "matlab", "kyun", "dangerous", "zyada",
        "sabhi", "saare", "tests", "test", "result", "results", "doctor", "sugar", "check", "there", "these",
        "where", "when", "should", "would", "could", "hello", "thanks", "ghabrane", "tension", "khana", "khaana",
        "avoid", "diet", "previous", "pichli", "compare", "improve", "dobara", "fasting", "timing", "price",
        "booking", "mujhe", "kitni", "batayein", "bataiye", "samjhao", "samjha", "meaning", "means", "lower",
        "higher", "between", "mahine", "aapka", "hamara", "tumhara", "inka", "uska", "isko", "iska"}


def resolve(text: str, idx: TestIndex, used: set[int]) -> tuple[list[Match], list[list[str]]]:
    """Returns matches and groups of equally likely tests (to ask "did you mean ...?")."""
    toks = normalize(text, roman=True).split()
    terms = idx.term_list
    found: list[Match] = []
    ambiguous: list[list[str]] = []
    taken = set(used)
    for n in (3, 2, 1):
        for i in range(len(toks) - n + 1):
            span = range(i, i + n)
            if taken & set(span):
                continue
            window = toks[i:i + n]
            if window[0] in STOP or window[-1] in STOP or len("".join(window)) < MIN_CHARS:
                continue
            hits = process.extract(" ".join(window), terms, scorer=fuzz.ratio, limit=4, score_cutoff=CUTOFF)
            if not hits:
                continue
            top = hits[0][1]
            targets = sorted({t for term, score, _ in hits if score >= top - 2 for t in idx.terms[term]})
            tests_only = [t for t in targets if t.startswith("test:")] or targets
            if len(tests_only) > 1 and len({idx.test_group.get(t[5:], t) for t in tests_only}) >= 1 \
                    and top < 95 and len(tests_only) <= 3:
                ambiguous.append([t[5:] for t in tests_only if t.startswith("test:")])
            found += [Match(t, top / 100, "fuzzy", " ".join(window)) for t in tests_only[:1]]
            taken |= set(span)
    return found, [a for a in ambiguous if len(a) > 1]
