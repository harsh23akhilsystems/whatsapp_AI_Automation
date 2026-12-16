"""One report (already read by app/reports/pipeline.py) -> exact rows + searchable chunks in Postgres.

Safe to rerun: the same file is skipped once READY; a half-done report is written again from scratch, in one
transaction, so the bot never sees part of a report."""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from datetime import UTC, date, datetime
from typing import Any

from app import db
from app.config import settings
from app.privacy.family import person_key
from app.rag import chunk, store
from app.rag.embed import get_embedder
from app.reports import catalog as C

log = logging.getLogger("labbot.rag.ingest")
_DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y", "%d/%b/%Y",
                 "%d-%m-%y", "%d/%m/%y", "%d-%b-%y", "%b %d %Y", "%B %d %Y")
_DATE = r"(\d{4}-\d{2}-\d{2}|\d{1,2}[-/. ](?:\d{1,2}|[A-Za-z]{3,9})[-/. ,]+\d{2,4})"
_PRINTED = [re.compile(rf"{label}[^\n\d]{{0,25}}{_DATE}", re.I) for label in
            (r"report(?:ed)?\s*(?:date|on)", r"(?:sample\s*)?collect(?:ed|ion)\s*(?:date|on)?", r"\bdate\b")]
_LAB = re.compile(r"^\W*((?:[A-Z][\w.&']*\s+){0,4}(?:Labs?|Laborator(?:y|ies)|Diagnostics?|Pathology|Path ?Labs?)\b[\w &.]{0,30})", re.M)


def parse_date(text: str | None) -> date | None:
    s = re.sub(r"\s+", " ", (text or "").replace(",", " ")).strip()
    for fmt in _DATE_FORMATS:
        for part in (s, s[:10]):
            try:
                d = datetime.strptime(part, fmt).date()
            except ValueError:
                continue
            return d if 1990 <= d.year <= date.today().year + 1 else None
    return None


def report_date(rep: dict) -> date:
    """Given by the lab, else printed on the report, else the upload date."""
    given = parse_date(str(rep.get("report_date") or ""))
    if given:
        return given
    for rx in _PRINTED:
        m = rx.search(rep.get("raw_text") or "")
        d = parse_date(m[1]) if m else None
        if d:
            return d
    return (rep.get("created_at") or db.utcnow()).date()


def file_hash(rep: dict) -> str:
    if rep.get("pdf_sha256"):
        return rep["pdf_sha256"]
    return hashlib.sha256(f"{rep['report_id']}|{rep.get('structured')}".encode()).hexdigest()


def code_of(name: str) -> str:
    """Knowledge-base code, or a stable key made from the printed name for tests the KB doesn't know."""
    from app.knowledge.kb_repository import get_kb
    return get_kb().code_for(name) or "x:" + re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:60]


def test_rows(rep: dict) -> list[dict[str, Any]]:
    """Exact values. The flag is calculated here from this report's own range, never taken from an AI."""
    rows = []
    for t in C.enrich(rep):
        lo, hi = C.parse_range(t.get("reference_range") or "")
        rows.append({"code": code_of(t["test"]), "name": t["test"], "value": str(t["value"]), "unit": t.get("unit") or "",
                     "ref_low": lo, "ref_high": hi, "ref_text": t.get("reference_range") or "", "flag": t["status"],
                     "section": t["category"], "page": t.get("source_page"), "uncertain": bool(t.get("uncertain"))})
    return rows


def row_text(r: dict, d: date) -> str:
    """12-Dec-2026 | Lipid | Triglycerides 531 mg/dL (ref <150) HIGH"""
    ref = f" (ref {r['ref_text']})" if r["ref_text"] else ""
    flag = f" {r['flag'].upper()}" if r["flag"] != "unknown" else ""
    return f"{d:%d-%b-%Y} | {r['section']} | {r['name']} {r['value']} {r['unit']}".rstrip() + ref + flag


def chunks(rep: dict, rows: list[dict], d: date) -> list[dict[str, Any]]:
    out = [{"kind": "row", "section": r["section"], "page": r["page"], "content": row_text(r, d)} for r in rows]
    seen = set()
    for note in chunk.sections(rep.get("raw_text") or ""):
        head = f"Report {d:%d-%b-%Y} | Section: {note.section or 'General'} | "
        for part in chunk.split(note.text, size=chunk.SIZE - chunk.tokens(head)):
            if part not in seen:
                seen.add(part)
                out.append({"kind": "note", "section": note.section, "page": note.page, "content": head + part})
    return [{**c, "chunk_index": i} for i, c in enumerate(out)]


def index_report(external_id: str, *, force: bool = False) -> str:
    """READY | SKIPPED (same file already stored; `force`: it was read again, so replace it) | FAILED (nothing readable) | MISSING"""
    rep = db.col("reports").find_one({"report_id": external_id}, db.NO_PDF)
    if not rep or rep.get("erased_at"):
        return "MISSING"
    t0 = time.monotonic()
    phone, sha = rep["phone"], file_hash(rep)
    age = rep.get("patient_age")
    pid = store.upsert_patient(phone, person_key(rep), rep.get("patient_name"), float(age) if age else None, rep.get("patient_sex"))
    model = get_embedder()
    with store.session(phone, pid) as c:
        done = c.execute("SELECT r.external_id FROM reports r WHERE r.patient_id = %s AND r.file_hash = %s AND r.status = 'READY' "
                         "AND NOT EXISTS (SELECT 1 FROM report_chunks k WHERE k.report_id = r.id AND k.embed_model <> %s)",
                         (pid, sha, model.name)).fetchone()
        if done and done["external_id"] != external_id:  # the same PDF under a new report id: follow the new id
            c.execute("UPDATE reports SET external_id = %s WHERE patient_id = %s AND file_hash = %s", (external_id, pid, sha))
    if done and not force:
        return "SKIPPED"
    d, rows = report_date(rep), test_rows(rep)
    parts = chunks(rep, rows, d)
    vectors = model.passages([p["content"] for p in parts]) if parts else []
    if vectors and len(vectors[0]) != settings.embed_dim:
        raise RuntimeError(f"EMBED_DIM is {settings.embed_dim} but {model.name} gives {len(vectors[0])}")
    lab = _LAB.search((rep.get("raw_text") or "")[:600])
    from pgvector import Vector
    with store.session(phone, pid) as c:
        c.execute("DELETE FROM reports WHERE patient_id = %s AND (file_hash = %s OR external_id = %s)", (pid, sha, external_id))
        rid = c.execute("INSERT INTO reports (patient_id, external_id, report_date, lab_name, file_hash, created_at, status) "
                        "VALUES (%s, %s, %s, %s, %s, %s, 'PROCESSING') RETURNING id",
                        (pid, external_id, d, lab[1].strip() if lab else settings.lab_name, sha,
                         (rep.get("created_at") or db.utcnow()).replace(tzinfo=UTC))).fetchone()["id"]
        with c.cursor() as cur:
            cur.executemany(
                "INSERT INTO test_results (report_id, patient_id, report_date, code, name, value, unit, ref_low, ref_high, ref_text, "
                "flag, section, page, uncertain) VALUES (%(rid)s, %(pid)s, %(d)s, %(code)s, %(name)s, %(value)s, %(unit)s, "
                "%(ref_low)s, %(ref_high)s, %(ref_text)s, %(flag)s, %(section)s, %(page)s, %(uncertain)s)",
                [{**r, "rid": rid, "pid": pid, "d": d} for r in rows])
            cur.executemany(
                "INSERT INTO report_chunks (patient_id, report_id, report_date, kind, section, page, chunk_index, content, embedding, "
                "embed_model, embed_dim) VALUES (%(pid)s, %(rid)s, %(d)s, %(kind)s, %(section)s, %(page)s, %(chunk_index)s, "
                "%(content)s, %(v)s, %(model)s, %(dim)s)",
                [{**p, "pid": pid, "rid": rid, "d": d, "v": Vector(v), "model": model.name, "dim": model.dim}
                 for p, v in zip(parts, vectors, strict=True)])
        status = "READY" if rows else "FAILED"
        c.execute("UPDATE reports SET status = %s WHERE id = %s", (status, rid))
    log.info("indexed report=%s status=%s rows=%d notes=%d model=%s duration=%.2fs", external_id, status, len(rows),
             sum(p["kind"] == "note" for p in parts), model.name, time.monotonic() - t0)
    return status


async def index_safely(external_id: str, *, force: bool = False) -> str:
    """Called by the workers: a failure never blocks the report; the MongoDB path keeps answering."""
    if not store.enabled():
        return "OFF"
    try:
        return await asyncio.to_thread(index_report, external_id, force=force)
    except Exception as e:  # noqa: BLE001
        log.exception("indexing report=%s failed", external_id)
        from app.utils import record_error
        record_error("rag_ingest", f"{external_id}: {type(e).__name__}")
        return "ERROR"


def missing_reports() -> list[str]:
    """Reports that are read but not in Postgres yet (first start, or Postgres was down)."""
    ids = []
    for r in db.col("reports").find({"structured.tests.0": {"$exists": True}, "erased_at": {"$exists": False}},
                                    {"report_id": 1, "phone": 1, "patient_name": 1}):
        pid = store.patient_id(r["phone"], person_key(r))
        ready = None
        if pid:
            with store.session(r["phone"], pid) as c:
                ready = c.execute("SELECT 1 FROM reports WHERE external_id = %s AND status = 'READY'", (r["report_id"],)).fetchone()
        if not ready:
            ids.append(r["report_id"])
    return ids


async def start() -> None:
    """At startup: load the model before the first question, then index whatever is missing."""
    try:
        await asyncio.to_thread(lambda: get_embedder().query("warm up"))
        for rid in await asyncio.to_thread(missing_reports):
            await index_safely(rid)
    except Exception as e:  # noqa: BLE001 - the bot still answers from MongoDB
        log.error("multi-report store is not available (%s): answering from MongoDB only", type(e).__name__)
