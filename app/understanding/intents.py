"""Intent detection from the cues each handler declares (multilingual, typo-tolerant)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz, process

from app.understanding.normalizer import normalize


@dataclass(frozen=True)
class IntentSpec:
    name: str
    cues: tuple[str, ...]
    priority: int
    whole_message: bool = False


@dataclass(frozen=True)
class IntentHit:
    name: str
    score: float
    cue: str


@dataclass(frozen=True)
class _Cue:
    intent: str
    priority: int
    whole: bool
    text: str          # normalised cue
    fuzzy: bool        # single long word: also matched with a small typo


@lru_cache(maxsize=8)
def _table(specs: tuple[IntentSpec, ...]) -> tuple[_Cue, ...]:
    """All cues, normalised once (both scripts), duplicates removed."""
    out: dict[tuple[str, str], _Cue] = {}
    for sp in specs:
        for cue in sp.cues:
            for c in {normalize(cue), normalize(cue, roman=True)} - {""}:  # emoji-only cues normalise to nothing
                out[(sp.name, c)] = _Cue(sp.name, sp.priority, sp.whole_message, c, " " not in c and len(c) >= 6)
    return tuple(out.values())


def detect(text: str, specs: list[IntentSpec]) -> list[IntentHit]:
    """All intents whose cues appear, best first. A cue inside a longer matched cue of another intent
    doesn't count ("what is" inside "what is this")."""
    hits: dict[str, IntentHit] = {}
    for v in {normalize(text), normalize(text, roman=True)}:
        padded, toks = f" {v} ", v.split()
        long_toks = [t for t in toks if len(t) >= 5]
        for c in _table(tuple(specs)):
            if c.whole and len(toks) > c.text.count(" ") + 3:
                continue
            if f" {c.text} " in padded:
                m = 1.0
            elif c.fuzzy and long_toks and process.extractOne(c.text, long_toks, scorer=fuzz.ratio,
                                                              score_cutoff=88):
                m = 0.9
            else:
                continue
            score = c.priority * m + len(c.text) / 100 + (100 if c.whole and c.text == v else 0)
            if score > hits.get(c.intent, IntentHit("", 0, "")).score:
                hits[c.intent] = IntentHit(c.intent, score, c.text)
    found = list(hits.values())
    found = [h for h in found if not any(o.name != h.name and h.cue != o.cue and f" {h.cue} " in f" {o.cue} "
                                         for o in found)]
    return sorted(found, key=lambda h: -h.score)
