"""Intent detection from the cues each handler declares (multilingual, typo-tolerant)."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from rapidfuzz import fuzz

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


@lru_cache(maxsize=4096)
def _norm_cue(cue: str) -> tuple[str, str]:
    return normalize(cue), normalize(cue, roman=True)


def _cue_in(cue: str, text: str, toks: list[str]) -> float:
    """1.0 exact phrase, 0.9 single-word typo (>= 6 letters), 0 otherwise."""
    if f" {cue} " in f" {text} ":
        return 1.0
    if " " not in cue and len(cue) >= 6:
        best = max((fuzz.ratio(cue, t) for t in toks), default=0)
        if best >= 88:
            return 0.9
    return 0.0


def detect(text: str, specs: list[IntentSpec]) -> list[IntentHit]:
    """All intents whose cues appear, best first."""
    variants = {normalize(text), normalize(text, roman=True)}
    hits: dict[str, IntentHit] = {}
    for spec in specs:
        for cue in spec.cues:
            for c in set(_norm_cue(cue)) - {""}:  # emoji-only cues normalise to nothing
                for v in variants:
                    if spec.whole_message and len(v.split()) > len(c.split()) + 2:
                        continue
                    m = _cue_in(c, v, v.split())
                    if m:
                        score = spec.priority * m + len(c) / 100 + (100 if spec.whole_message and c == v else 0)
                        if score > hits.get(spec.name, IntentHit("", 0, "")).score:
                            hits[spec.name] = IntentHit(spec.name, score, c)
    found = list(hits.values())
    found = [h for h in found if not any(o.name != h.name and h.cue != o.cue and f" {h.cue} " in f" {o.cue} "
                                         for o in found)]
    return sorted(found, key=lambda h: -h.score)
