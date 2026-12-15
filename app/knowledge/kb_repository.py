"""Loads tests_kb.yaml and links it to the tests printed in a report."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import yaml

from app.understanding.normalizer import normalize

KB_PATH = Path(__file__).with_name("tests_kb.yaml")


@dataclass
class KBTest:
    code: str
    group: str
    display: str
    names: list[str]
    aliases: list[str]
    measures: str = ""
    causes_high: list[str] = field(default_factory=list)
    causes_low: list[str] = field(default_factory=list)
    doctor: str = ""
    retest_months: int | None = None
    fasting_hours: int | None = None
    si: dict[str, Any] | None = None


@dataclass
class KBGroup:
    key: str
    category: str
    names: list[str]
    label: dict[str, str]
    tips_high: dict[str, list[str]]
    tips_low: dict[str, list[str]]


class KnowledgeBase(Protocol):
    def test(self, code: str) -> KBTest | None: ...
    def group(self, key: str) -> KBGroup | None: ...
    def code_for(self, report_test_name: str) -> str | None: ...


class YamlKnowledgeBase:
    def __init__(self, path: Path = KB_PATH) -> None:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.version = str(data.get("version", ""))
        self.reviewed_by = str(data.get("reviewed_by") or "")
        self.reviewed_on = str(data.get("reviewed_on") or "")
        self.tests = {t["code"]: KBTest(**t) for t in data["tests"]}
        self.groups = {k: KBGroup(key=k, **v) for k, v in data["groups"].items()}
        self._by_category = {g.category: g for g in self.groups.values()}
        self._name_index = {normalize(n): code for code, t in self.tests.items() for n in t.names}

    def test(self, code: str) -> KBTest | None:
        return self.tests.get(code)

    def group(self, key: str) -> KBGroup | None:
        return self.groups.get(key)

    def group_for_category(self, category: str) -> KBGroup | None:
        return self._by_category.get(category)

    @lru_cache(maxsize=4096)  # noqa: B019 - one KB instance per process
    def code_for(self, report_test_name: str) -> str | None:
        """Link a printed test name ("Cholesterol Total", "LDL Cholesterol Direct") to a KB code."""
        n = normalize(report_test_name)
        if n in self._name_index:
            return self._name_index[n]
        stripped = normalize(report_test_name.split("(")[0])
        if stripped in self._name_index:
            return self._name_index[stripped]
        from rapidfuzz import fuzz, process
        best = process.extractOne(n, list(self._name_index), scorer=fuzz.token_sort_ratio, score_cutoff=88)
        return self._name_index[best[0]] if best else None


@lru_cache(maxsize=1)
def get_kb() -> YamlKnowledgeBase:
    return YamlKnowledgeBase()
