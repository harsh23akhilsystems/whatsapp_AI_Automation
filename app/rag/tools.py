"""The only ways to read the store: fixed, parameterised queries. No AI writes SQL, and none of these takes a
patient from text: `Scope` is built from the WhatsApp number (and, on a family phone, the person already chosen)."""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from app.config import settings
from app.privacy.family import person_key
from app.rag import store, timewords
from app.rag.embed import get_embedder

RRF_K = 60


def today() -> date:
    return date.today()


TOP_N, TOP_K = 20, 5


@dataclass
class Report:
    id: int
    external_id: str
    report_date: date
    lab_name: str


@dataclass
class Scope:
    """Whose data this turn may read. `log` collects tools, scores and timings (never shown to the patient)."""
    phone: str
    patient_id: int
    reports: list[Report] = field(default_factory=list)   # READY only, newest first
    log: dict[str, Any] = field(default_factory=lambda: {"tools": [], "scores": [], "ms": 0})

    def note(self, tool: str, t0: float) -> None:
        self.log["tools"].append(tool)
        self.log["ms"] += round((time.monotonic() - t0) * 1000)

    def by_external(self, external_id: str) -> Report | None:
        return next((r for r in self.reports if r.external_id == external_id), None)


def open_scope(phone: str, report: dict) -> Scope | None:
    """The patient behind this phone and the report the chat is about. None: not indexed yet."""
    pid = store.patient_id(phone, person_key(report))
    if pid is None:
        return None
    with store.session(phone, pid) as c:
        rows = c.execute("SELECT id, external_id, report_date, lab_name FROM reports WHERE patient_id = %s AND status = 'READY' "
                         "ORDER BY report_date DESC, created_at DESC, id DESC", (pid,)).fetchall()
    s = Scope(phone, pid, [Report(**r) for r in rows])
    return s if s.by_external(report["report_id"]) else None


# ----------------------------------------------------------------- which report

def get_latest_report(s: Scope) -> Report | None:
    s.note("get_latest_report", time.monotonic())
    return s.reports[0] if s.reports else None


def get_report_by_date(s: Scope, date_text: str) -> list[Report]:
    """Several when they share the date (the patient picks one); none if there is no such report."""
    s.note("get_report_by_date", time.monotonic())
    ref = timewords.parse(date_text)
    return [s.reports[i] for i in timewords.pick(ref, [r.report_date for r in s.reports])] if ref else []


# ------------------------------------------------------------------- exact values

_COLS = "report_id, report_date, code, name, value, unit, ref_low, ref_high, ref_text, flag, section, page, uncertain"


def report_rows(s: Scope, report_ids: list[int]) -> list[dict]:
    t0 = time.monotonic()
    with store.session(s.phone, s.patient_id) as c:
        rows = c.execute(f"SELECT {_COLS} FROM test_results WHERE patient_id = %s AND report_id = ANY(%s) ORDER BY report_date DESC, id",
                         (s.patient_id, report_ids)).fetchall()
    s.note("report_rows", t0)
    return rows


def get_test_history(s: Scope, code: str, limit: int = 12, months: int = 0) -> list[dict]:
    """One test across all reports, newest first."""
    t0 = time.monotonic()
    since = today() - timedelta(days=round(30.5 * months)) if months else date(1990, 1, 1)
    with store.session(s.phone, s.patient_id) as c:
        rows = c.execute(f"SELECT DISTINCT ON (t.report_date, t.report_id) {', '.join('t.' + x.strip() for x in _COLS.split(','))} "
                         "FROM test_results t JOIN reports r ON r.id = t.report_id AND r.status = 'READY' "
                         "WHERE t.patient_id = %s AND t.code = %s AND t.report_date >= %s "
                         "ORDER BY t.report_date DESC, t.report_id, t.id LIMIT %s", (s.patient_id, code, since, limit)).fetchall()
    s.note("get_test_history", t0)
    return rows


def compare_reports(s: Scope, a: int, b: int) -> list[tuple[dict, dict]]:
    """(newer, older) rows of every test both reports have."""
    rows = report_rows(s, [a, b])
    s.log["tools"][-1] = "compare_reports"
    old: dict[str, dict] = {}
    for r in rows:
        if r["report_id"] == b:
            old.setdefault(r["code"], r)
    out, seen = [], set()
    for r in rows:
        if r["report_id"] == a and r["code"] in old and r["code"] not in seen:
            seen.add(r["code"])
            out.append((r, old[r["code"]]))
    return out


def list_abnormal(s: Scope, report_id: int) -> list[dict]:
    rows = [r for r in report_rows(s, [report_id]) if r["flag"] in ("low", "high")]
    s.log["tools"][-1] = "list_abnormal"
    return rows


# ------------------------------------------------------------------- hybrid search

_WORD = re.compile(r"[^\W_]{2,}")


def search_reports(s: Scope, query: str, report_ids: list[int] | None = None, *, sections: set[str] | None = None,
                   terms: list[str] | None = None, kind: str = "", k: int = TOP_K) -> list[dict]:
    """Vector top 20 + keyword top 20, merged with RRF, reranked to `k`. [] when nothing is relevant enough.

    `terms`: printed test names for the words in the question ("sugar" -> HbA1c, Glucose), so a Hinglish question
    also finds English text. `sections`: the report sections the question is about (used to rerank)."""
    t0 = time.monotonic()
    from pgvector import Vector
    words = list(dict.fromkeys(w.lower() for w in _WORD.findall(" ".join([query, *(terms or [])]))
                               if w.lower() not in _STOP))[:24]
    vec = Vector(get_embedder().query(" ".join([query, *(terms or [])[:6]])))
    where = "patient_id = %(pid)s AND (%(ids)s::bigint[] IS NULL OR report_id = ANY(%(ids)s)) AND (%(kind)s = '' OR kind = %(kind)s)"
    args = {"pid": s.patient_id, "ids": report_ids, "kind": kind, "v": vec, "q": " | ".join(f"'{w}'" for w in words), "n": TOP_N}
    cols = "id, report_id, report_date, kind, section, page, content, 1 - (embedding <=> %(v)s) AS score"
    with store.session(s.phone, s.patient_id) as c:
        c.execute("SET LOCAL hnsw.iterative_scan = strict_order")  # keep looking until enough rows of THIS patient are found
        dense = c.execute(f"SELECT {cols} FROM report_chunks WHERE {where} ORDER BY embedding <=> %(v)s LIMIT %(n)s", args).fetchall()
        sparse = c.execute(f"SELECT {cols} FROM report_chunks WHERE {where} AND tsv @@ to_tsquery('simple', %(q)s) "
                           "ORDER BY ts_rank_cd(tsv, to_tsquery('simple', %(q)s), 1) DESC LIMIT %(n)s", args).fetchall() if words else []
    merged: dict[int, dict] = {}
    for ranked in (dense, sparse):
        for rank, r in enumerate(ranked):
            merged.setdefault(r["id"], {**r, "rrf": 0.0})["rrf"] += 1 / (RRF_K + rank + 1)
    topic = topic_words(query)
    for r in merged.values():  # a word of the question that only one or two comments have ("potassium") settles it
        mine = _words(r["content"])
        r["rare"] = sum(1 for w in topic if w in mine and sum(w in _words(o["content"]) for o in merged.values()) <= 2)
    keyword_ids = {r["id"] for r in sparse}
    best = sorted(merged.values(), key=lambda r: -_rerank(r, sections, words))[:k]
    out = [r for r in best if _relevant(r, sections, keyword_ids)]
    if not sections and any(r["rare"] for r in out):
        out = [r for r in out if r["rare"]]
    s.log["scores"] += [round(r["score"], 3) for r in best]
    s.note("search_reports", t0)
    return out


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text)}


def topic_words(question: str) -> list[str]:
    """What the question is about, once "what did the doctor write" is taken away."""
    from app.rag.timewords import words_left
    return [w for w in words_left(question) if w not in _STOP]


def _rerank(r: dict, sections: set[str] | None, words: list[str]) -> float:
    """RRF order, moved by what the words alone don't show: the right section, how many question words it has."""
    text = r["content"].lower()
    share = sum(w in text for w in words) / len(words) if words else 0.0
    return r["rrf"] * 10 + 0.35 * r["score"] + 0.25 * share + 0.3 * min(r["rare"], 2) + (0.3 if sections and r["section"] in sections else 0.0)


def _relevant(r: dict, sections: set[str] | None, keyword_ids: set[int]) -> bool:
    """Named section: it must be that section, or share its words. Otherwise the meaning must be close enough."""
    if sections:
        return r["section"] in sections or (r["id"] in keyword_ids and r["score"] >= settings.rag_min_score)
    return r["score"] >= settings.rag_min_score or r["rare"] > 0


_STOP = set("""sahab sir madam ne de di do kiya kiye kari kuch anything something written comment remark remarks advice advise advised suggest suggested suggestion
mention mentioned pathologist dr tippani salah there any wrote in of to is it se ho tha thi the and for are was what did does has have how why with from that this about your you my me tell show give please report reports
result results test tests value values lab doctor doctors note notes comment comments said say says wrote write written kya hai hain
ka ki ke ko se mein me par pe ye yeh wo woh mera meri mere mujhe batao bataiye likha likhi likhe kaha bola aur bhi kyun kaise kab
baare bare wali wala section general dec jan feb mar apr may jun jul aug sep oct nov ref high low normal""".split())
