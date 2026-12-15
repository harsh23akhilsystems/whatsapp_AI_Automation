"""Searchable terms for the tests in ONE report: printed names + KB names + patient aliases + groups."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from app.knowledge.kb_repository import YamlKnowledgeBase
from app.understanding.normalizer import normalize

# too short / too common in Hindi chat to match on their own ("na" = no, "k" = ki)
AMBIGUOUS_SHORT = {"na", "k", "cl", "ca", "h", "alt", "ast", "rbs"}


@dataclass
class TestIndex:
    terms: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    joined: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    group_tests: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    test_group: dict[str, str] = field(default_factory=dict)

    def add(self, term: str, target: str) -> None:
        for t in {normalize(term), normalize(term, roman=True)}:
            if not t or t in AMBIGUOUS_SHORT:
                continue
            self.terms[t].add(target)
            self.joined[t.replace(" ", "")].add(target)

    @property
    def term_list(self) -> list[str]:
        return list(self.terms)


def build_index(tests: list[dict], kb: YamlKnowledgeBase) -> TestIndex:
    idx = TestIndex()
    for t in tests:
        target = f"test:{t['test']}"
        idx.add(t["test"], target)
        idx.add(t["test"].split("(")[0], target)
        code = t.get("code")
        kt = kb.test(code) if code else None
        group = kt.group if kt else (kb.group_for_category(t.get("category", "")) or _none()).key
        if kt:
            for n in kt.names + kt.aliases + [kt.display]:
                idx.add(n, target)
        if group:
            idx.group_tests[group].append(t["test"])
            idx.test_group[t["test"]] = group
    for key, tests_in_group in idx.group_tests.items():
        g = kb.group(key)
        if g and tests_in_group:
            for n in g.names:
                idx.add(n, f"group:{key}")
    return idx


class _none:  # noqa: N801 - tiny null object
    key = ""
