"""Loading a patient's reports and their assessed tests, with an in-process warm cache.

The assessed tests (status, severity, previous value, KB code, group) are computed once per report
version and cached; `warm()` is called when a report becomes READY, so questions never wait on it.
(Interface-first: a Redis cache can replace `_cache` for several processes.)"""
from __future__ import annotations

from collections import OrderedDict
from typing import Protocol

from app import db
from app.knowledge.kb_repository import get_kb
from app.reports import catalog as C

_cache: "OrderedDict[tuple, list[dict]]" = OrderedDict()
_indexes: dict[int, object] = {}  # id(assessed tests list) -> TestIndex, dropped with the cache entry
_MAX = 512


class ReportRepository(Protocol):
    def latest_with_older(self, phone: str, limit: int = 3) -> list[dict]: ...
    def assessed(self, report: dict, older: list[dict]) -> list[dict]: ...


def _key(report: dict, older: list[dict]) -> tuple:
    ex = report.get("extraction") or {}
    tests = (report.get("structured") or {}).get("tests", [])
    return (report["report_id"], len(tests), ex.get("status"), ex.get("processed_pages"),
            tuple(o["report_id"] for o in older))


def _link(tests: list[dict]) -> list[dict]:
    kb = get_kb()
    for t in tests:
        code = kb.code_for(t["test"])
        kt = kb.test(code) if code else None
        g = kb.group(kt.group) if kt else kb.group_for_category(t.get("category", ""))
        t["code"], t["group"] = code, (g.key if g else "")
    return tests


class MongoReportRepository:
    def latest_with_older(self, phone: str, limit: int = 3) -> list[dict]:
        from app.ai.answer import load_reports
        return load_reports(phone, limit)

    def assessed(self, report: dict, older: list[dict]) -> list[dict]:
        key = _key(report, older)
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
        tests = _link(C.enrich(report, older))
        _cache[key] = tests
        if len(_cache) > _MAX:
            _indexes.pop(id(_cache.popitem(last=False)[1]), None)
        return tests

    def index(self, tests: list[dict]):  # noqa: ANN201 - TestIndex (import cycle)
        """Search index of a report's tests, built once per cached report version."""
        from app.understanding.test_index import build_index
        idx = _indexes.get(id(tests))
        if idx is None:
            idx = _indexes[id(tests)] = build_index(tests, get_kb())
        return idx


def warm(report_id: str) -> None:
    """Pre-compute the assessed tests when a report becomes ready."""
    rep = db.col("reports").find_one({"report_id": report_id}, {"phone": 1})
    if not rep:
        return
    repo = MongoReportRepository()
    reports = repo.latest_with_older(rep["phone"])
    latest = next((r for r in reports if r["report_id"] == report_id), None)
    if latest:
        repo.assessed(latest, [r for r in reports if r["report_id"] != report_id])
