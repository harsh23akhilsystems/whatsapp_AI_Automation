"""Admin API + a tiny HTML dashboard."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app import audit, db
from app.ai.llm import estimate_cost
from app.config import settings
from app.reports import pipeline
from app.routes.ingest import require_key
from app.utils import is_valid_phone, mask_phone
from app.whatsapp.client import budget_used

router = APIRouter(prefix="/admin")


def _auth(key: str | None) -> None:
    require_key(key, settings.admin_api_key)


@router.get("/status")
def status(x_api_key: str | None = Header(default=None)):
    _auth(x_api_key)
    used = budget_used()
    outbox: dict[str, int] = {}
    for o in db.col("outbox").find({}, {"status": 1}):
        outbox[o.get("status", "?")] = outbox.get(o.get("status", "?"), 0) + 1
    counts = {
        "patients": db.col("patients").count_documents({}),
        "reports": db.col("reports").count_documents({}),
        "messages": db.col("messages").count_documents({}),
        "outbox": outbox,
        "open_handoffs": db.col("handoffs").count_documents({"resolved": False}),
    }
    per_model: dict[str, list[int]] = {}
    for u in db.col("ai_usage").find({}, {"model": 1, "prompt_tokens": 1, "completion_tokens": 1}):
        t = per_model.setdefault(u.get("model", "?"), [0, 0, 0])
        t[0] += int(u.get("prompt_tokens") or 0)
        t[1] += int(u.get("completion_tokens") or 0)
        t[2] += 1
    usage = [(m, p, c, n) for m, (p, c, n) in per_model.items()]
    last_errors = [{"at": e["created_at"].isoformat(), "source": e.get("source"), "message": e.get("message")}
                   for e in db.col("error_log").find().sort("_id", -1).limit(10)]
    llm_usage = [{"model": m, "prompt_tokens": int(p or 0), "completion_tokens": int(c or 0), "calls": n,
                     "est_cost_usd": round(estimate_cost(m, int(p or 0), int(c or 0)), 4)} for m, p, c, n in usage]
    return {
        "mode": settings.whatsapp_mode,
        "live_budget": {"limit": settings.live_message_budget, "used": used,
                        "remaining": max(0, settings.live_message_budget - used)},
        "live_allowed_numbers": [mask_phone(n) for n in settings.live_allowed_numbers],
        "llm_model": settings.llm_model, "llm_configured": settings.llm_enabled,
        "prompt_version": settings.prompt_version,
        "counts": counts, "llm_usage": llm_usage, "last_errors": last_errors, "assistant": _assistant_metrics(),
        "database": {"engine": "mongodb", "name": settings.mongodb_db, "reachable": db.ping()},
    }


def _assistant_metrics(days: int = 7) -> dict:
    """Last N days: how replies were produced (code vs AI), safety events, open alerts by type, report states.
    Counts only: no texts, no phone numbers."""
    since = db.utcnow() - timedelta(days=days)
    intents: dict[str, int] = {}
    events = {"emergency": 0, "medicine_blocked": 0, "ungrounded_numbers": 0, "language_mismatch": 0,
              "fallback_grounded": 0, "llm_error": 0, "critical_nudge": 0}
    for m in db.col("messages").find({"direction": "out", "created_at": {"$gte": since}}, {"meta": 1}):
        meta = m.get("meta") or {}
        k = meta.get("intent") or meta.get("kind") or "other"
        intents[k] = intents.get(k, 0) + 1
        for e in meta.get("events") or []:
            key = e.split(":")[0]
            if key in events:
                events[key] += 1
    alerts: dict[str, int] = {}
    for h in db.col("handoffs").find({"resolved": False}, {"type": 1}):
        alerts[h.get("type", "human")] = alerts.get(h.get("type", "human"), 0) + 1
    states: dict[str, int] = {}
    for r in db.col("reports").find({}, {"state": 1, "extraction.status": 1}):
        s = r.get("state") or (r.get("extraction") or {}).get("status") or "legacy"
        states[s] = states.get(s, 0) + 1
    by_ai = intents.get("explain_test", 0) + intents.get("llm", 0)
    return {"days": days, "replies_by_intent": intents, "answered_by_code": sum(intents.values()) - by_ai,
            "answered_by_ai": by_ai, "safety_events": events, "open_alerts": alerts, "report_states": states}


@router.get("/conversations/{phone}")
def conversation(phone: str, x_api_key: str | None = Header(default=None), limit: int = 200):
    _auth(x_api_key)
    if not is_valid_phone(phone):
        raise HTTPException(422, "invalid phone")
    audit.log("staff_viewed_chat", phone=phone, actor="admin")
    msgs = list(db.col("messages").find({"phone": phone}).sort("_id", -1).limit(limit))
    reports = db.col("reports").find({"phone": phone}, db.NO_PDF).sort("created_at", -1)
    return {
        "phone": phone,
        "reports": [{"report_id": r["report_id"], "report_date": r.get("report_date"),
                     "parse_status": r.get("parse_status"),
                     "tests": len((r.get("structured") or {}).get("tests", []))} for r in reports],
        "messages": [{"at": m["created_at"].isoformat(), "direction": m["direction"], "type": m.get("msg_type"),
                      "text": m.get("text", ""), "meta": m.get("meta") or {}} for m in reversed(msgs)],
    }


@router.get("/handoffs")
def handoffs(x_api_key: str | None = Header(default=None), include_resolved: bool = False):
    _auth(x_api_key)
    q = {} if include_resolved else {"resolved": False}
    return [{"id": h["_id"], "phone": h["phone"], "type": h.get("type", "human"), "report_id": h.get("report_id"),
             "reason": h.get("reason", ""), "resolved": h.get("resolved", False),
             "at": h["created_at"].isoformat()} for h in db.col("handoffs").find(q).sort("_id", -1)]


@router.post("/handoffs/{handoff_id}/resolve")
def resolve(handoff_id: int, x_api_key: str | None = Header(default=None)):
    _auth(x_api_key)
    h = db.col("handoffs").find_one_and_update({"_id": handoff_id}, {"$set": {"resolved": True}})
    if not h:
        raise HTTPException(404, "not found")
    if not db.col("handoffs").find_one({"phone": h["phone"], "type": "human", "resolved": False}):
        db.col("patients").update_one({"_id": h["phone"]}, {"$unset": {"bot_paused_until": ""}})  # bot resumes
    return {"ok": True}


class StaffReply(BaseModel):
    text: str


@router.post("/conversations/{phone}/reply")
async def staff_reply(phone: str, body: StaffReply, x_api_key: str | None = Header(default=None)):
    """A staff member writes to the patient: the bot stays quiet for this chat until released
    (or HANDOFF_PAUSE_HOURS pass). Emergencies are still answered by the bot."""
    _auth(x_api_key)
    if not is_valid_phone(phone) or not body.text.strip():
        raise HTTPException(422, "phone and text are required")
    from app.ai import memory
    from app.ai.answer import pause_bot
    from app.whatsapp.client import get_client
    res = await get_client().send_text(phone, body.text.strip()[:4000])
    memory.save_message(phone, "out", body.text.strip()[:4000], meta={"kind": "staff", "outbox_id": res.outbox_id})
    pause_bot(phone)
    audit.log("staff_replied", phone=phone, actor="staff", details={"outbox_id": res.outbox_id})
    return {"status": res.status, "bot_paused": True}


@router.post("/conversations/{phone}/release")
def staff_release(phone: str, x_api_key: str | None = Header(default=None)):
    """Staff are done: the bot answers this patient again."""
    _auth(x_api_key)
    from app.ai.answer import resume_bot
    resume_bot(phone)
    audit.log("returned_to_bot", phone=phone, actor="staff")
    return {"bot_paused": False}


@router.get("/reports/{report_id}/extraction")
def extraction(report_id: str, x_api_key: str | None = Header(default=None)):
    """Page-by-page reading result (no test values, no report text)."""
    _auth(x_api_key)
    r = db.col("reports").find_one({"report_id": report_id}, {"extraction": 1, "parse_status": 1, "structured.tests": 1})
    if not r:
        raise HTTPException(404, "not found")
    return {"report_id": report_id, "parse_status": r.get("parse_status"),
            "tests_found": len((r.get("structured") or {}).get("tests", [])), "extraction": r.get("extraction") or {}}


@router.post("/reports/{report_id}/reprocess")
async def reprocess(report_id: str, x_api_key: str | None = Header(default=None)):
    """Read a stored report again with the current pipeline (in the background). Uses Claude for
    picture pages, so it has a small cost."""
    _auth(x_api_key)
    r = db.col("reports").find_one({"report_id": report_id}, {"pdf": 1, "extraction.status": 1, "state": 1})
    if not r:
        raise HTTPException(404, "not found")
    if not r.get("pdf"):
        raise HTTPException(422, "this report has no stored PDF")
    if (r.get("extraction") or {}).get("status") in ("pending", "processing"):
        raise HTTPException(409, "this report is already being read")
    upd: dict = {"$set": {"extraction.status": "pending"}}
    if r.get("state") == "needs_review":  # a better reading should reach the patient as a summary
        upd["$unset"] = {"ready_notified": ""}
    db.col("reports").update_one({"report_id": report_id}, upd)
    pipeline.schedule(report_id)
    return {"report_id": report_id, "extraction_status": "pending"}


@router.get("", response_class=HTMLResponse)
def admin_page():
    """The staff dashboard (app/routes/staff.html)."""
    from app.routes.staff import staff_page
    return staff_page()
