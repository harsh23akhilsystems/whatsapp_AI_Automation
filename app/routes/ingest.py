"""POST /reports/ingest - called by the existing Smart Lab Report system."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import uuid

import httpx
from bson.binary import Binary
from fastapi import APIRouter, Header, HTTPException, Request
from pymongo.errors import DuplicateKeyError

from app import audit, consent, db
from app.config import settings
from app.db import utcnow
from app.flow import deliver_on_ready
from app.privacy.crypto import enabled as crypto_on
from app.privacy.crypto import seal
from app.reports import pipeline
from app.reports.extract import code_summary, compute_flag
from app.utils import is_valid_phone, mask_phone, normalize_phone

router = APIRouter()
log = logging.getLogger("labbot.ingest")
MAX_PDF_BYTES = 15 * 1024 * 1024  # stored inside the MongoDB report document (16 MB limit)


def require_key(provided: str | None, expected: str) -> None:
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="invalid API key")


def _safe_id(rid: str) -> str:
    rid = re.sub(r"[^A-Za-z0-9_\-]", "_", rid.strip())[:80]
    if not rid:
        raise HTTPException(422, "invalid report_id")
    return rid


def _record_opt_in(phone: str, opt_in: str, source: str) -> None:
    if opt_in in ("1", "true", "yes", "on", "y"):
        if consent.status(phone) == "out" and source != "patient_request":
            audit.log("consent_in_ignored", phone=phone, actor="lab_upload",
                      details={"why": "patient opted out on WhatsApp; only the patient can opt back in"})
        else:
            consent.record(phone, "in", source, actor="lab_upload")
    elif opt_in in ("0", "false", "no", "off", "n"):
        consent.record(phone, "out", source, actor="lab_upload")


def _num(v: object) -> float | None:
    try:
        return float(str(v)) if v not in (None, "") else None
    except ValueError:
        return None


async def _download_pdf(url: str) -> bytes:
    if not url.lower().startswith(("http://", "https://")):
        raise HTTPException(422, "pdf_url must be http(s)")
    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
        r = await c.get(url)
    if r.status_code != 200:
        raise HTTPException(422, f"could not download pdf_url (HTTP {r.status_code})")
    return r.content


def _structured_from_json(report_json) -> tuple[dict, str]:  # noqa: ANN001
    """Accept {"tests":[...], "summary":..} or a bare list; build a text rendition for grounding."""
    if isinstance(report_json, str):
        report_json = json.loads(report_json)
    tests_in = report_json.get("tests") if isinstance(report_json, dict) else report_json
    tests = []
    for t in tests_in or []:
        value, ref = str(t.get("value", "")).strip(), str(t.get("reference_range", "") or "").strip()
        if not t.get("test") or not value:
            continue
        flag = compute_flag(value, ref) or (t.get("flag") if t.get("flag") in ("low", "normal", "high") else "unknown")
        tests.append({"test": str(t["test"]), "section": str(t.get("section", "")), "value": value,
                      "unit": str(t.get("unit", "")), "reference_range": ref, "flag": flag})
    summary = (report_json.get("summary") if isinstance(report_json, dict) else None) or code_summary(tests)
    text = "\n".join(f"{t['test']}: {t['value']} {t['unit']} (ref {t['reference_range']})" for t in tests)
    return {"tests": tests, "summary": summary}, text


@router.post("/reports/ingest")
async def ingest(request: Request, x_api_key: str | None = Header(default=None)):
    require_key(x_api_key, settings.lab_api_key)
    ctype = request.headers.get("content-type", "")
    pdf_bytes: bytes | None = None
    if "multipart/form-data" in ctype:
        form = await request.form()
        data = {k: v for k, v in form.items() if not hasattr(v, "read")}
        upload = form.get("pdf_file")
        if upload is not None and hasattr(upload, "read"):
            pdf_bytes = await upload.read()
    else:
        try:
            data = await request.json()
        except Exception:
            raise HTTPException(422, "body must be JSON or multipart/form-data") from None

    phone = normalize_phone(str(data.get("phone", "")))
    if not is_valid_phone(phone):
        raise HTTPException(422, "phone must be E.164 digits without '+', e.g. 919876543210")
    report_id = _safe_id(str(data.get("report_id") or f"RPT-{uuid.uuid4().hex[:10]}"))
    patient_name = (data.get("patient_name") or None)
    report_date = (data.get("report_date") or None)
    doctor = {k: str(data.get(k) or "").strip()[:120] for k in ("doctor_name", "doctor_phone", "hospital_name")}
    doctor["hospital_address"] = str(data.get("hospital_address") or "").strip()[:300]
    extra = {"patient_dob": str(data.get("patient_dob") or "").strip()[:20] or None,
             "patient_sex": str(data.get("patient_sex") or "").strip().lower()[:10] or None,
             "patient_age": _num(data.get("patient_age"))}
    opt_in = str(data.get("whatsapp_opt_in") or "").strip().lower()  # captured at registration / billing
    opt_in_source = str(data.get("opt_in_source") or "lab_registration").strip()[:60]
    _record_opt_in(phone, opt_in, opt_in_source)  # before any early return (e.g. a re-upload of the same PDF)
    if doctor["doctor_phone"]:
        dp = normalize_phone(doctor["doctor_phone"])
        dp = "91" + dp if len(dp) == 10 else dp
        if not is_valid_phone(dp):
            raise HTTPException(422, "doctor_phone must be a mobile number, e.g. 9876543210 or 919876543210")
        doctor["doctor_phone"] = dp
    test_names = data.get("test_names")
    if isinstance(test_names, list):
        test_names = ", ".join(map(str, test_names))

    if db.col("reports").find_one({"report_id": report_id}, {"_id": 1}):
        raise HTTPException(409, f"report_id {report_id} already ingested") from None

    if pdf_bytes is None and data.get("pdf_url"):
        pdf_bytes = await _download_pdf(str(data["pdf_url"]))

    raw_text, structured, status = "", {"tests": [], "summary": ""}, "partial"
    extraction: dict = {}
    background = False
    sha = None
    if pdf_bytes:
        if len(pdf_bytes) > MAX_PDF_BYTES or not pdf_bytes.startswith(b"%PDF"):
            raise HTTPException(422, "pdf must be a PDF file under 15 MB")
        try:
            pages = await asyncio.to_thread(pipeline.analyse_pdf, pdf_bytes)
        except pipeline.PdfUnreadable:
            raise HTTPException(422, "the PDF is damaged or protected and could not be opened") from None
        sha = pipeline.pdf_hash(pdf_bytes)
        same = db.col("reports").find_one({"phone": phone, "pdf_sha256": sha},
                                          {"report_id": 1, "extraction.status": 1, "parse_status": 1,
                                           "template_sent": 1})
        if same and not data.get("report_id"):  # the same PDF uploaded again
            delivery_status = "duplicate_upload"
            if not same.get("template_sent") and consent.may_message(phone):
                delivery_status = await deliver_on_ready(same["report_id"])  # held earlier (e.g. no consent): send now
            return {"report_id": same["report_id"], "parse_status": same.get("parse_status"), "duplicate": True,
                    "extraction_status": (same.get("extraction") or {}).get("status"),
                    "delivery_status": delivery_status, "mode": settings.whatsapp_mode,
                    "consent_ok": consent.may_message(phone)}
        cached = db.col("reports").find_one(  # same file already read for this patient: reuse, no AI cost
            {"phone": phone, "pdf_sha256": sha, "extraction.status": "completed"},
            {"raw_text": 1, "structured": 1, "parse_status": 1, "extraction": 1, "report_id": 1})
        if cached:
            raw_text, structured, status = cached["raw_text"], cached["structured"], cached["parse_status"]
            extraction = {**cached["extraction"], "reused_from": cached["report_id"]}
        elif len(pages) <= settings.extract_inline_max_pages and all(p.kind != "visual" for p in pages):
            ex, raw_text = await pipeline.extract_report(pdf_bytes, phone=phone, report_id=report_id)
            fields = pipeline.to_report_fields(ex, raw_text)
            structured, status, extraction = fields["structured"], fields["parse_status"], fields["extraction"]
        else:  # long or picture-based: answer the upload now, read every page in the background
            background = True
            extraction = {"status": "pending", "total_pages": len(pages), "processed_pages": 0,
                          "picture_pages": sum(p.kind == "visual" for p in pages)}
    if data.get("report_json"):
        structured, json_text = _structured_from_json(data["report_json"])
        raw_text = raw_text or json_text
        status = "ok" if structured["tests"] else status
        if not background:
            extraction = {**extraction, "status": "completed" if structured["tests"] else "failed"}
    if not pdf_bytes and not data.get("report_json"):
        raise HTTPException(422, "provide pdf_file, pdf_url or report_json")

    now = utcnow()
    db.col("patients").update_one(
        {"_id": phone},
        {"$setOnInsert": {"created_at": now, "last_inbound_at": None, **({} if patient_name else {"name": None})},
         **({"$set": {"name": patient_name}} if patient_name else {})},
        upsert=True)
    try:
        db.insert("reports", {"report_id": report_id, "phone": phone, "patient_name": patient_name,
                              "report_date": report_date, "test_names": test_names,
                              "raw_text": raw_text, "structured": structured, "parse_status": status,
                              "pdf": Binary(seal(pdf_bytes)) if pdf_bytes else None, "pdf_encrypted": crypto_on(),
                              "pdf_size": len(pdf_bytes) if pdf_bytes else 0, "pdf_sha256": sha,
                              "extraction": extraction,
                              **{k: v or None for k, v in doctor.items()}, **extra})
    except DuplicateKeyError:  # same report_id sent twice at the same moment
        raise HTTPException(409, f"report_id {report_id} already ingested") from None

    if background:  # the patient hears nothing until the report is ready (pipeline calls deliver_on_ready)
        pipeline.schedule(report_id)
        delivery_status = "after_processing"
    else:
        from app.rag.ingest import index_safely
        await index_safely(report_id)
        delivery_status = await deliver_on_ready(report_id)
    log.info("ingested %s for %s (parse=%s, extraction=%s, delivery=%s)", report_id, mask_phone(phone), status,
             extraction.get("status"), delivery_status)
    return {"report_id": report_id, "parse_status": status, "tests_found": len(structured.get("tests", [])),
            "extraction_status": extraction.get("status"), "total_pages": extraction.get("total_pages"),
            "processed_pages": extraction.get("processed_pages"),
            "unreadable_pages": extraction.get("unreadable_pages", []) + extraction.get("failed_pages", []),
            "delivery_status": delivery_status, "mode": settings.whatsapp_mode,
            "consent_ok": consent.may_message(phone)}
