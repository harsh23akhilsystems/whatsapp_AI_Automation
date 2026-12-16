"""Whole-document understanding for lab-report PDFs: every page, any layout.

Why this exists: the original reader only used the PDF's text layer and only the first 12,000
characters. Reports whose pages are pictures (e.g. re-saved through PDFsharp: one full-page image
per page) therefore produced no values at all, and long text reports lost every page after ~10.

Per page (page numbers are kept everywhere):
  1. Native text  - pdfplumber text + tables. Enough real text -> "native".
  2. Quality check - too little text, or mostly a picture -> the page is "visual".
  3. Vision        - visual pages are rendered (pypdfium2, long edge <= VISION_MAX_EDGE_PX, JPEG) and
                     sent in small batches to the configured Claude model, which transcribes the page
                     and lists its test rows. Batches run concurrently, with retries and timeouts.
  4. OCR fallback  - only if vision is off or failed for a page, and a local Tesseract with English
                     data is installed. OCR values are marked uncertain (digit misreads are common).
  5. Structuring   - native/OCR page text goes to Claude in page-sized chunks (no truncation), each test
                     carrying its source page. Without Claude, a rule-based table parser is used.
  6. Validation    - pydantic models; a value is kept only if it literally appears in the text of its
                     own page; flags come from the printed range where computable; nothing is guessed.

Status: completed (every page processed) | partially_completed (some values, some pages unreadable or
failed) | failed (no reliable values) | pending/processing while it runs. Logs never contain names,
phone numbers, values or report text.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from typing import Literal

import pdfplumber
from pydantic import BaseModel, Field, field_validator

from app import db
from app.ai import schemas
from app.ai.llm import LLMError, get_llm
from app.config import BASE_DIR, settings
from app.reports.extract import _squash, code_summary, compute_flag, rule_based_parse
from app.reports.line_parser import merge_ocr_passes, parse_text

log = logging.getLogger("labbot.pipeline")

Status = Literal["pending", "processing", "completed", "partially_completed", "failed"]
PAGE_STAMP_RE = re.compile(r"^\s*page\s+\d+\s*(of|/)\s*\d+\s*$", re.I | re.M)


class PdfUnreadable(Exception):
    """The file is not a PDF that can be opened (corrupted, encrypted, truncated)."""


# ----------------------------------------------------------------- models ---

class TestResult(BaseModel):
    test: str
    section: str = ""
    value: str
    unit: str = ""
    reference_range: str = ""
    flag: Literal["low", "normal", "high", "unknown"] = "unknown"
    source_page: int = Field(ge=1)
    method: Literal["native", "vision", "ocr", "rules"]
    confidence: float = Field(ge=0, le=1)
    uncertain: bool = False

    @field_validator("test", "section", "value", "unit", "reference_range", mode="before")
    @classmethod
    def _clean(cls, v):  # noqa: ANN001
        return re.sub(r"\s+", " ", str(v or "")).strip()[:200]

    @field_validator("test", "value")
    @classmethod
    def _required(cls, v: str) -> str:
        if not v:
            raise ValueError("empty")
        return v


class PageResult(BaseModel):
    page: int
    method: Literal["native", "vision", "ocr", "blank", "none"]
    status: Literal["ok", "unreadable", "failed", "skipped"]
    chars: int = 0
    note: str = ""


class Extraction(BaseModel):
    status: Status
    total_pages: int = 0
    processed_pages: int = 0
    unreadable_pages: list[int] = []
    failed_pages: list[int] = []
    skipped_pages: list[int] = []
    methods: dict[str, int] = {}
    pages: list[PageResult] = []
    tests: list[TestResult] = []
    dropped_values: int = 0
    warnings: list[str] = []
    summary: str = ""
    duration_s: float = 0.0

    @property
    def parse_status(self) -> str:
        """Legacy field used by the console/admin."""
        if self.status == "completed":
            return "ok" if all(t.method != "rules" for t in self.tests) else "rule_based"
        return "partial"


@dataclass
class _Page:
    no: int
    text: str = ""
    tables: list = field(default_factory=list)
    useful: int = 0
    image_cover: float = 0.0
    has_ink: bool = False  # any text, image or drawing at all
    kind: str = "native"   # native | visual | blank
    final_text: str = ""
    method: str = "none"
    status: str = "ok"
    note: str = ""


# ------------------------------------------------------- step 1+2: native ---

def analyse_pdf(pdf_bytes: bytes) -> list[_Page]:
    """Native text/tables for every page and the visual-page decision. Raises PdfUnreadable."""
    try:
        pdf = pdfplumber.open(io.BytesIO(pdf_bytes))
    except Exception as e:  # pdfminer raises many types for damaged files
        raise PdfUnreadable(type(e).__name__) from e
    pages: list[_Page] = []
    try:
        if not pdf.pages:
            raise PdfUnreadable("no pages")
        for i, p in enumerate(pdf.pages, start=1):
            pg = _Page(no=i)
            try:
                raw = p.extract_text() or ""
                pg.tables = [[[(c or "").strip() for c in row] for row in t] for t in (p.extract_tables() or [])]
                area = float(p.width * p.height) or 1.0
                pg.image_cover = min(1.0, sum(max(0.0, (im["x1"] - im["x0"]) * (im["bottom"] - im["top"]))
                                              for im in p.images) / area)
                # a page with one short typed comment (a typed sentence, no picture) is not a scan or a chart
                short_note = not p.images and any(len(re.findall(r"[^\W\d_]{2,}", ln)) >= 6 for ln in raw.splitlines())
                pg.has_ink = bool(raw.strip() or p.images or p.rects or p.lines or p.curves)
            except Exception as e:  # one bad page must not lose the others  # noqa: BLE001
                log.warning("page %d: native read failed (%s)", i, type(e).__name__)
                raw, pg.has_ink, pg.image_cover, short_note = "", True, 1.0, False
            pg.text = PAGE_STAMP_RE.sub("", raw).strip()
            pg.useful = sum(ch.isalnum() for ch in pg.text)
            if not pg.has_ink:
                pg.kind = "blank"
            elif pg.useful < (20 if short_note else settings.native_min_chars) or (pg.image_cover >= 0.6 and pg.useful < 400):
                pg.kind = "visual"
            pages.append(pg)
    except PdfUnreadable:
        raise
    except Exception as e:  # noqa: BLE001
        raise PdfUnreadable(type(e).__name__) from e
    finally:
        pdf.close()
    return pages


def page_count(pdf_bytes: bytes) -> int:
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            return len(pdf.pages)
    except Exception as e:  # noqa: BLE001
        raise PdfUnreadable(type(e).__name__) from e


# ------------------------------------------------------------- rendering ---

def render_pages(pdf_bytes: bytes, page_nos: list[int], max_edge: int) -> dict[int, bytes]:
    """JPEG per page, long edge <= max_edge px (enough for small print, cheap for the model)."""
    import pypdfium2 as pdfium

    out: dict[int, bytes] = {}
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        for no in page_nos:
            page = doc[no - 1]
            w, h = page.get_size()
            img = page.render(scale=max_edge / max(w, h, 1)).to_pil().convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=82, optimize=True)
            out[no] = buf.getvalue()
            page.close()
    finally:
        doc.close()
    return out


# ------------------------------------------------------------------- OCR ---

_OCR_OK: bool | None = None
OCR_EDGES = (3508, 2600)  # every scanned page is read at two sizes; see merge_ocr_passes


def _tessdata() -> list[str]:
    d = settings.tessdata_dir
    return ["--tessdata-dir", d] if d else []


def ocr_available() -> bool:
    global _OCR_OK
    if settings.report_ocr == "off":
        return False
    if _OCR_OK is None:
        _OCR_OK = False
        exe = shutil.which("tesseract")
        if exe:
            try:
                langs = subprocess.run([exe, "--list-langs", *_tessdata()], capture_output=True, text=True, timeout=10)
                _OCR_OK = "eng" in (langs.stdout + langs.stderr).split()
            except (OSError, subprocess.SubprocessError):
                _OCR_OK = False
    return _OCR_OK


def ocr_image(jpeg: bytes) -> str:
    r = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6", *_tessdata()], input=jpeg,
                       capture_output=True, timeout=120, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else ""


def render_for_ocr(pdf_bytes: bytes, page_nos: list[int], edge: int) -> dict[int, bytes]:
    """Grey, high-contrast PNG per page. One thread only: pdfium is not thread-safe."""
    import pypdfium2 as pdfium
    from PIL import ImageOps
    out: dict[int, bytes] = {}
    doc = pdfium.PdfDocument(pdf_bytes)
    try:
        for no in page_nos:
            page = doc[no - 1]
            img = page.render(scale=edge / max(*page.get_size(), 1)).to_pil().convert("L")
            buf = io.BytesIO()
            ImageOps.autocontrast(img, cutoff=1).save(buf, format="PNG")
            out[no] = buf.getvalue()
            page.close()
    finally:
        doc.close()
    return out


async def _ocr_pages(pdf_bytes: bytes, pages: list[_Page]) -> dict[int, str]:
    """Reads scanned pages on this machine. Returns the second reading of each page (the first is the text)."""
    sem, readings = asyncio.Semaphore(max(1, (os.cpu_count() or 2) - 2)), []
    for edge in OCR_EDGES:
        images = await asyncio.to_thread(render_for_ocr, pdf_bytes, [p.no for p in pages], edge)

        async def one(no: int, images: dict[int, bytes] = images) -> tuple[int, str]:
            async with sem:
                return no, PAGE_STAMP_RE.sub("", await asyncio.to_thread(ocr_image, images[no])).strip()
        readings.append(dict(await asyncio.gather(*(one(p.no) for p in pages))))
    for p in pages:
        txt = readings[0][p.no]
        if sum(ch.isalnum() for ch in txt) >= settings.native_min_chars:
            p.final_text, p.method, p.status, p.note = txt, "ocr", "ok", ""
        else:
            p.method, p.status, p.note = "ocr", "unreadable", "OCR found no text"
    return readings[1]


def _rows_by_rules(p: _Page, second_reading: str) -> list[TestResult]:
    """Test rows of one page without AI: tables first, then text lines; the same row found twice counts once."""
    from app.knowledge.kb_repository import get_kb
    if p.method == "ocr":
        rows = merge_ocr_passes(parse_text(p.final_text), parse_text(second_reading))
    else:
        rows = rule_based_parse(p.tables) + parse_text(p.final_text)
    out, seen = [], set()
    for row in rows:
        key = (get_kb().code_for(row["test"]) or _squash(row["test"]), _squash(row["value"]))
        if key in seen:
            continue
        seen.add(key)
        ocr = p.method == "ocr"
        try:
            out.append(TestResult(**row, source_page=p.no, method="ocr" if ocr else "rules",
                                  confidence=0.6 if ocr else 0.9, uncertain=ocr))
        except ValueError:
            continue
    return out


# ---------------------------------------------------------------- vision ---

def _prompt(name: str) -> str:
    return (BASE_DIR / "prompts" / name).read_text(encoding="utf-8")


async def _with_retries(coro_factory, what: str):  # noqa: ANN001
    """Retry transient model failures with exponential backoff (the SDK already retries 429/5xx twice)."""
    delay = 2.0
    for attempt in range(settings.extract_retries + 1):
        try:
            return await coro_factory()
        except LLMError as e:
            msg = str(e)
            permanent = msg.startswith(("auth", "bad request", "model or endpoint", "model declined"))
            if permanent or attempt == settings.extract_retries:
                raise
            log.warning("%s failed (attempt %d): %s; retrying in %.0fs", what, attempt + 1, msg[:80], delay)
            await asyncio.sleep(delay)
            delay *= 2


async def _vision_batch(batch: list[tuple[int, bytes]], phone: str | None) -> dict[int, dict]:
    content: list[dict] = []
    for no, jpeg in batch:
        content.append({"type": "text", "text": f"Page {no}:"})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                    "data": base64.b64encode(jpeg).decode()}})
    content.append({"type": "text", "text": f"Read pages {', '.join(str(n) for n, _ in batch)}."})
    data = await _with_retries(lambda: get_llm().chat_json(
        [{"role": "system", "content": _prompt("page_vision_v1.txt")}, {"role": "user", "content": content}],
        purpose="page_vision", phone=phone, schema=schemas.PAGE_VISION, model=settings.vision_model or None,
        max_tokens=16000, effort="low", timeout=settings.vision_timeout_s), "vision batch")
    wanted = {n for n, _ in batch}
    out: dict[int, dict] = {}
    for p in data.get("pages") or []:
        try:
            no = int(p.get("page"))
        except (TypeError, ValueError):
            continue
        if no in wanted:  # ignore pages the model invented
            out[no] = p
    return out


# ----------------------------------------------------------- structuring ---

def _chunks(pages: list[_Page], limit: int) -> list[list[_Page]]:
    out, cur, size = [], [], 0
    for p in pages:
        t = len(p.final_text)
        if cur and size + t > limit:
            out.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += t
    if cur:
        out.append(cur)
    return out


async def _structure_chunk(chunk: list[_Page], phone: str | None) -> list[dict]:
    body = "\n\n".join(f"=== Page {p.no} ===\n{p.final_text[: settings.extract_chunk_chars]}" for p in chunk)
    data = await _with_retries(lambda: get_llm().chat_json(
        [{"role": "system", "content": _prompt("normalise_v2.txt")},
         {"role": "user", "content": f"<report_pages>\n{body}\n</report_pages>"}],
        purpose="normalise", phone=phone, schema=schemas.NORMALISE_PAGES, effort="low",
        timeout=settings.vision_timeout_s), "structuring")
    return [t for t in (data.get("tests") or []) if isinstance(t, dict)]


def _make_test(t: dict, page: _Page, method: str, page_texts: dict[int, str]) -> TestResult | None:
    """Validate one extracted row. The value must literally appear on its page (or, failing that,
    on exactly the page we then attribute it to)."""
    value = str(t.get("value", "")).strip()
    if not value or _squash(value) in ("", "[unclear]"):
        return None
    no = page.no
    if _squash(value) not in _squash(page_texts.get(no, "")):
        hits = [n for n, txt in page_texts.items() if _squash(value) in _squash(txt)]
        if not hits:
            return None
        no = hits[0]
    ref = str(t.get("reference_range", "") or "").strip()
    printed = str(t.get("flag", "") or t.get("flag_printed", "")).lower()
    flag = compute_flag(value, ref) or (printed if printed in ("low", "normal", "high") else "unknown")
    unclear = bool(t.get("unclear")) or "[unclear]" in (ref + str(t.get("unit", ""))).lower()
    conf = {"native": 0.95, "vision": 0.85, "ocr": 0.6}[method] - (0.4 if unclear else 0)
    try:
        return TestResult(test=t.get("test", ""), section=t.get("section", ""), value=value,
                          unit=t.get("unit", ""), reference_range=ref.replace("[unclear]", "").strip(),
                          flag=flag, source_page=no, method=method, confidence=round(conf, 2),
                          uncertain=unclear or method == "ocr")
    except ValueError:
        return None


# ------------------------------------------------------------- the driver ---

async def extract_report(pdf_bytes: bytes, *, phone: str | None = None,
                         report_id: str = "-") -> tuple[Extraction, str]:
    """Returns the validated extraction and the page-marked text ("[Page N]" blocks) that grounds chat."""
    t0 = time.monotonic()
    warnings: list[str] = []
    try:
        pages = await asyncio.to_thread(analyse_pdf, pdf_bytes)
    except PdfUnreadable as e:
        log.warning("extraction report=%s status=failed reason=unopenable(%s)", report_id, e)
        return Extraction(status="failed", warnings=["The PDF could not be opened (damaged or protected)."]), ""

    total = len(pages)
    if total > settings.extract_max_pages:
        warnings.append(f"Only the first {settings.extract_max_pages} of {total} pages were processed.")
        for p in pages[settings.extract_max_pages:]:
            p.status, p.note = "skipped", "over page limit"
    active = [p for p in pages if p.status != "skipped"]
    for p in active:
        if p.kind == "native":
            p.final_text, p.method = p.text, "native"
        elif p.kind == "blank":
            p.method = "blank"

    visual = [p for p in active if p.kind == "visual"]
    use_vision = settings.report_vision and settings.llm_enabled and settings.pdf_to_llm
    if use_vision and len(visual) > settings.vision_max_pages:
        warnings.append(f"Only {settings.vision_max_pages} picture pages are read per report; "
                        f"{len(visual) - settings.vision_max_pages} were skipped.")
        for p in visual[settings.vision_max_pages:]:
            p.status, p.note = "skipped", "over picture-page limit"
        visual = visual[: settings.vision_max_pages]

    vision_rows: dict[int, list[dict]] = {}
    second: dict[int, str] = {}
    if visual:
        images = await asyncio.to_thread(render_pages, pdf_bytes, [p.no for p in visual],
                                         settings.vision_max_edge_px) if use_vision else {}
        need_ocr: list[_Page] = []
        if use_vision:
            sem = asyncio.Semaphore(max(1, settings.vision_concurrency))
            size = max(1, settings.vision_batch_pages)
            batches = [visual[i:i + size] for i in range(0, len(visual), size)]

            async def run(batch: list[_Page]) -> None:
                async with sem:
                    try:
                        res = await _vision_batch([(p.no, images[p.no]) for p in batch], phone)
                    except LLMError as e:
                        log.warning("extraction report=%s vision batch pages=%s failed: %s", report_id,
                                    [p.no for p in batch], str(e)[:80])
                        res = {}
                        for p in batch:
                            p.status, p.note = "failed", "vision error"
                for p in batch:
                    r = res.get(p.no)
                    if r is None:
                        if p.status != "failed":
                            p.status, p.note = "failed", "page missing from vision result"
                        continue
                    kind = str(r.get("page_kind", ""))
                    p.method = "vision"
                    if kind == "unreadable" or (not r.get("text") and kind != "blank"):
                        p.status, p.note = "unreadable", "too unclear to read"
                    else:
                        p.status, p.final_text = "ok", str(r.get("text") or "").strip()
                        vision_rows[p.no] = [t for t in (r.get("tests") or []) if isinstance(t, dict)]

            try:
                await asyncio.wait_for(asyncio.gather(*(run(b) for b in batches)),
                                       timeout=settings.extract_timeout_s)
            except TimeoutError:
                warnings.append("Reading took too long; some pages were not finished.")
                for p in visual:
                    if p.method != "vision" and p.status == "ok":
                        p.status, p.note = "failed", "timeout"
            need_ocr = [p for p in visual if p.status == "failed"]
        else:
            need_ocr = visual
            if not ocr_available():
                warnings.append("Scanned pages need local OCR (Tesseract with English data), which is not installed.")
        if need_ocr and ocr_available():
            second = await _ocr_pages(pdf_bytes, need_ocr)
        for p in need_ocr:
            if p.method not in ("ocr", "vision"):
                p.method, p.status = "none", ("failed" if p.status == "failed" else "unreadable")
                p.note = p.note or "no reader available for picture pages"

    # ---- structure + validate
    page_texts = {p.no: p.final_text for p in pages if p.final_text}
    tests: list[TestResult] = []
    dropped = 0
    for p in active:
        for row in vision_rows.get(p.no, []):
            tr = _make_test(row, p, "vision", page_texts)
            if tr:
                tests.append(tr)
            else:
                dropped += 1
    text_pages = [p for p in active if p.status == "ok" and p.method in ("native", "ocr") and p.final_text]
    structured_by_llm = False
    if text_pages and settings.llm_enabled and settings.pdf_to_llm:
        chunks = _chunks(text_pages, settings.extract_chunk_chars)
        results = await asyncio.gather(*(_structure_chunk(c, phone) for c in chunks), return_exceptions=True)
        by_no = {p.no: p for p in text_pages}
        for chunk, res in zip(chunks, results, strict=True):
            if isinstance(res, Exception):
                warnings.append(f"Values on pages {chunk[0].no}-{chunk[-1].no} could not be structured.")
                log.warning("extraction report=%s structuring pages %d-%d failed: %s", report_id, chunk[0].no,
                            chunk[-1].no, type(res).__name__)
                continue
            structured_by_llm = True
            for row in res:
                try:
                    pg = by_no.get(int(row.get("source_page")), chunk[0])
                except (TypeError, ValueError):
                    pg = chunk[0]
                tr = _make_test(row, pg, pg.method if pg.method in ("native", "ocr") else "native", page_texts)
                if tr:
                    tests.append(tr)
                else:
                    dropped += 1
    if text_pages and not structured_by_llm:  # the normal way: rules on this machine, no page sent to the AI
        for p in text_pages:
            tests += _rows_by_rules(p, second.get(p.no, ""))

    seen: set[tuple] = set()
    unique: list[TestResult] = []
    for t in sorted(tests, key=lambda t: (t.source_page, -t.confidence)):
        key = (t.test.lower(), _squash(t.value), t.unit.lower(), t.source_page)
        if key not in seen:
            seen.add(key)
            unique.append(t)

    results = [PageResult(page=p.no, method=p.method if p.method in ("native", "vision", "ocr", "blank") else "none",
                          status=p.status, chars=len(p.final_text), note=p.note) for p in pages]
    ok = [r for r in results if r.status == "ok"]
    ex = Extraction(
        status="processing", total_pages=total, processed_pages=len(ok),
        unreadable_pages=[r.page for r in results if r.status == "unreadable"],
        failed_pages=[r.page for r in results if r.status == "failed"],
        skipped_pages=[r.page for r in results if r.status == "skipped"],
        methods={m: sum(r.method == m and r.status == "ok" for r in results) for m in ("native", "vision", "ocr", "blank")},
        pages=results, tests=unique, dropped_values=dropped, warnings=warnings,
        summary=code_summary([t.model_dump() for t in unique]),
        duration_s=round(time.monotonic() - t0, 2))
    if dropped:
        ex.warnings.append(f"{dropped} value(s) were left out because they could not be verified on their page.")
    if not unique:
        ex.status = "failed"
    elif len(ok) == total and not any(p.method == "ocr" for p in pages):  # OCR may have missed rows: say so
        ex.status = "completed"
    else:
        ex.status = "partially_completed"
    log.info("extraction report=%s status=%s pages=%d processed=%d native=%d vision=%d ocr=%d blank=%d "
             "unreadable=%s failed=%s skipped=%d tests=%d dropped=%d duration=%.1fs", report_id, ex.status, total,
             ex.processed_pages, ex.methods["native"], ex.methods["vision"], ex.methods["ocr"], ex.methods["blank"],
             ex.unreadable_pages, ex.failed_pages, len(ex.skipped_pages), len(unique), dropped, ex.duration_s)
    return ex, page_text(results, page_texts)


def page_text(pages: list[PageResult], texts: dict[int, str]) -> str:
    return "\n\n".join(f"[Page {p.page}]\n{texts[p.page]}" for p in pages if texts.get(p.page))


# ------------------------------------------------- storage + background ---

def to_report_fields(ex: Extraction, raw_text: str) -> dict:
    return {
        "raw_text": raw_text,
        "structured": {"tests": [t.model_dump() for t in ex.tests], "summary": ex.summary},
        "parse_status": ex.parse_status,
        "extraction": ex.model_dump(exclude={"tests", "summary"}),
    }


_TASKS: set[asyncio.Task] = set()


def pdf_hash(pdf_bytes: bytes) -> str:
    return hashlib.sha256(pdf_bytes).hexdigest()


async def process_report(report_id: str) -> None:
    """Background job: read the stored PDF, save the result. Safe to re-run."""
    rep = db.col("reports").find_one({"report_id": report_id}, {"pdf": 1, "phone": 1})
    if not rep or not rep.get("pdf"):
        return
    db.col("reports").update_one({"report_id": report_id}, {"$set": {"extraction.status": "processing"}})
    try:
        ex, text = await extract_report(db.load_pdf(report_id) or b"", phone=rep["phone"], report_id=report_id)
        db.col("reports").update_one({"report_id": report_id}, {"$set": to_report_fields(ex, text)})
        from app.rag.ingest import index_safely
        await index_safely(report_id, force=True)
    except Exception as e:  # never leave a report stuck in "processing"
        log.exception("extraction report=%s crashed", report_id)
        db.col("reports").update_one({"report_id": report_id}, {"$set": {
            "extraction.status": "failed", "parse_status": "partial",
            "extraction.warnings": [f"Internal error while reading the report ({type(e).__name__})."]}})
        from app.utils import record_error
        record_error("extraction", f"{report_id}: {type(e).__name__}")
    try:  # send the PDF + summary now (once), and answer a question asked while waiting
        from app.flow import deliver_on_ready
        status = await deliver_on_ready(report_id)
        log.info("report %s delivery after reading: %s", report_id, status)
    except Exception as e:  # noqa: BLE001
        log.exception("delivery after reading failed for %s", report_id)
        from app.utils import record_error
        record_error("delivery", f"{report_id}: {type(e).__name__}")


def schedule(report_id: str) -> None:
    task = asyncio.create_task(process_report(report_id))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


async def drain() -> None:
    """Wait for running background extractions (tests and shutdown)."""
    while _TASKS:
        await asyncio.gather(*list(_TASKS), return_exceptions=True)


def resume_unfinished() -> int:
    """After a restart, re-run reports left in pending/processing."""
    ids = [r["report_id"] for r in db.col("reports").find(
        {"extraction.status": {"$in": ["pending", "processing"]}, "pdf": {"$ne": None}}, {"report_id": 1})]
    for rid in ids:
        schedule(rid)
    return len(ids)
