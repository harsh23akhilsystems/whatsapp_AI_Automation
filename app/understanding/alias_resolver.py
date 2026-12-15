"""Layer 1: exact match of word windows (and their joined form, "non hdl" -> "nonhdl") against the
report's terms. Longest window first; a word is used by one match only."""
from __future__ import annotations

from app.domain.models import Match
from app.understanding.normalizer import normalize
from app.understanding.test_index import TestIndex

MAX_WINDOW = 5


def _prefer_tests(targets: set[str]) -> set[str]:
    tests = {t for t in targets if t.startswith("test:")}
    return tests or targets


def resolve(text: str, idx: TestIndex) -> tuple[list[Match], set[int]]:
    best: tuple[list[Match], set[int]] = ([], set())
    for roman in (False, True):
        toks = normalize(text, roman=roman).split()
        found, used, i = [], set(), 0
        while i < len(toks):
            for n in range(min(MAX_WINDOW, len(toks) - i), 0, -1):
                window = toks[i:i + n]
                key = " ".join(window)
                targets = idx.terms.get(key) or idx.joined.get("".join(window))
                if targets:
                    found += [Match(t, 1.0, "alias", key) for t in sorted(_prefer_tests(targets))]
                    used |= set(range(i, i + n))
                    i += n
                    break
            else:
                i += 1
        if len(found) > len(best[0]):
            best = (found, used)
    return best
