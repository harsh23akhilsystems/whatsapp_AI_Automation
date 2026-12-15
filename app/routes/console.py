"""Lab console: one friendly page to upload a report PDF, send it to a WhatsApp number, and watch
the patient's conversation with the AI. Upload goes through the normal /reports/ingest endpoint
(LAB_API_KEY); the chat view needs ADMIN_API_KEY. Nothing here bypasses mode, budget or allow-list."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import HTMLResponse, Response

from app import audit, db
from app.config import settings
from app.routes.ingest import require_key
from app.utils import is_valid_phone, normalize_phone
from app.whatsapp.client import budget_used
from app.whatsapp.templates import interactive_view

router = APIRouter()


@router.get("/console/info")
def info():
    """Public, no secrets: lets the page show which mode it is in."""
    return {"mode": settings.whatsapp_mode, "lab_name": settings.lab_name,
            "simulator": settings.simulator_enabled, "ai_ready": settings.llm_enabled,
            "consent_required": settings.consent_required}


@router.get("/console/chat/{phone}")
def chat(phone: str, x_api_key: str | None = Header(default=None)):
    require_key(x_api_key, settings.admin_api_key)
    audit.log("staff_viewed_chat", phone=phone, actor="console")
    phone = normalize_phone(phone)
    if not is_valid_phone(phone):
        raise HTTPException(422, "invalid phone")
    pat = db.col("patients").find_one({"_id": phone}) or {}
    reports = db.col("reports").find({"phone": phone}, {"raw_text": 0}).sort("created_at", -1)
    ins = db.col("messages").find({"phone": phone, "direction": "in"}).sort("_id", 1)
    outs = db.col("outbox").find({"phone": phone, "status": {"$ne": "superseded"}}).sort("_id", 1)
    items = [{"dir": "in", "kind": m.get("msg_type"), "text": m.get("text", ""), "at": m["created_at"].isoformat()}
             for m in ins]
    items += [{"dir": "out", "id": o["_id"], "kind": o["kind"], "status": o["status"], "mode": o.get("mode"),
               "text": o.get("text", ""), "error": o.get("error"),
               "has_pdf": bool(o["kind"] in ("document", "template") and o.get("pdf_report_id")),
               "ui": interactive_view(o.get("payload")),
               "at": o["created_at"].isoformat()} for o in outs]
    rep = [{"report_id": r["report_id"], "report_date": r.get("report_date"), "parse_status": r.get("parse_status"),
            "tests": len((r.get("structured") or {}).get("tests", [])),
            "reading": {k: (r.get("extraction") or {}).get(k) for k in
                        ("status", "total_pages", "processed_pages", "unreadable_pages", "failed_pages")}}
           for r in reports]
    name = pat.get("name")
    items.sort(key=lambda x: (x["at"], 0 if x["dir"] == "in" else 1))
    used = budget_used()
    return {"phone": phone, "patient_name": name, "reports": rep, "items": items,
            "mode": settings.whatsapp_mode,
            "allowed_live": phone in settings.live_allowed_numbers,
            "budget": {"limit": settings.live_message_budget, "used": used,
                       "remaining": max(0, settings.live_message_budget - used)}}


@router.get("/console/recent")
def recent(x_api_key: str | None = Header(default=None), limit: int = 8):
    """Latest patients a report was sent to, with a one-line delivery state, for the side list."""
    require_key(x_api_key, settings.admin_api_key)
    out: list[dict] = []
    for r in db.col("reports").find({}, {"phone": 1, "patient_name": 1, "created_at": 1}).sort("created_at", -1).limit(200):
        if any(o["phone"] == r["phone"] for o in out):
            continue
        doc = db.col("outbox").find_one({"phone": r["phone"], "kind": {"$in": ["document", "template"]},
                                         "pdf_report_id": {"$ne": None}, "status": {"$ne": "superseded"}},
                                        {"status": 1}, sort=[("_id", -1)])
        asked = db.col("messages").count_documents({"phone": r["phone"], "direction": "in", "msg_type": "text"})
        pat = db.col("patients").find_one({"_id": r["phone"]}, {"name": 1}) or {}
        out.append({"phone": r["phone"], "name": pat.get("name") or r.get("patient_name"),
                    "sent_at": r["created_at"].isoformat(), "doc_status": doc["status"] if doc else None,
                    "questions": int(asked)})
        if len(out) >= max(1, min(limit, 50)):
            break
    return out


@router.get("/console/media/{outbox_id}")
def media(outbox_id: int, x_api_key: str | None = Header(default=None)):
    require_key(x_api_key, settings.admin_api_key)
    r = db.col("outbox").find_one({"_id": outbox_id}, {"pdf_report_id": 1})
    pdf = db.load_pdf((r or {}).get("pdf_report_id"))
    if not pdf:
        raise HTTPException(404, "no media")
    audit.log("staff_opened_pdf", report_id=(r or {}).get("pdf_report_id"), actor="console",
              phone=(db.col("reports").find_one({"report_id": (r or {}).get("pdf_report_id")}, {"phone": 1}) or {}).get("phone"))
    return Response(pdf, media_type="application/pdf")


@router.get("/", response_class=HTMLResponse)
def page():
    return HTMLResponse(PAGE)


PAGE = (Path(__file__).parent / "console.html").read_text(encoding="utf-8")
