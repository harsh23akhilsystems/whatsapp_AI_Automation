"""Staff dashboard API (/admin/...): inbox, alerts and call-backs, delivery status per report, review queue,
notifications. Every staff view of a patient's chat is written to audit_log (DPDP access log)."""
from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from app import audit, db
from app.config import BASE_DIR, settings
from app.routes.ingest import require_key
from app.utils import mask_phone

router = APIRouter(prefix="/admin")
URGENT = ("emergency", "critical_value", "callback", "unanswered", "send_failed", "template_failed", "callback_overdue")
PAGE = (BASE_DIR / "app" / "routes" / "staff.html")


def _auth(key: str | None) -> None:
    require_key(key, settings.admin_api_key)


def _iso(d) -> str | None:  # noqa: ANN001
    return d.isoformat() if d else None


@router.get("/inbox")
def inbox(x_api_key: str | None = Header(default=None), limit: int = 50):
    """Chats that need a person first (open alerts, unanswered, staff mode), then the most recent."""
    _auth(x_api_key)
    now = db.utcnow()
    open_h: dict[str, list[dict]] = {}
    for h in db.col("handoffs").find({"resolved": False}, {"phone": 1, "type": 1, "due_at": 1}):
        open_h.setdefault(h["phone"], []).append(h)
    phones: dict[str, dict] = {}
    for m in db.col("messages").find({}, {"phone": 1, "direction": 1, "text": 1, "created_at": 1, "pending_reply": 1,
                                         "msg_type": 1}).sort("_id", -1).limit(3000):
        p = phones.setdefault(m["phone"], {"last": m, "pending": 0})
        p["pending"] += bool(m.get("pending_reply"))
    for ph in open_h:
        phones.setdefault(ph, {"last": None, "pending": 0})
    rows = []
    for ph, info in phones.items():
        pat = db.col("patients").find_one({"_id": ph}, {"name": 1, "bot_paused_until": 1, "consent": 1}) or {}
        alerts = sorted({h.get("type", "human") for h in open_h.get(ph, [])})
        overdue = any(h.get("due_at") and h["due_at"] < now for h in open_h.get(ph, []))
        staff = bool(pat.get("bot_paused_until") and pat["bot_paused_until"] > now)
        last = info["last"] or {}
        rows.append({"phone": ph, "masked": mask_phone(ph), "name": pat.get("name"), "alerts": alerts,
                     "urgent": any(a in URGENT for a in alerts), "overdue": overdue, "staff_mode": staff,
                     "waiting": info["pending"], "consent": (pat.get("consent") or {}).get("status", "unknown"),
                     "last_text": (last.get("text") or "")[:90], "last_dir": last.get("direction"),
                     "last_at": _iso(last.get("created_at"))})
    rows.sort(key=lambda r: (not r["overdue"], not r["urgent"], not r["waiting"], not r["alerts"],
                             -(_ts(r["last_at"]))))
    return rows[:limit]


def _ts(iso: str | None) -> float:
    from datetime import datetime
    return datetime.fromisoformat(iso).timestamp() if iso else 0.0


@router.get("/alerts")
def alerts(x_api_key: str | None = Header(default=None)):
    _auth(x_api_key)
    now = db.utcnow()
    out = []
    for h in db.col("handoffs").find({"resolved": False, "type": {"$ne": "review"}}).sort("_id", -1):
        out.append({"id": h["_id"], "phone": h["phone"], "masked": mask_phone(h["phone"]), "type": h.get("type"),
                    "report_id": h.get("report_id"), "reason": h.get("reason", ""), "at": _iso(h["created_at"]),
                    "due_at": _iso(h.get("due_at")), "overdue": bool(h.get("due_at") and h["due_at"] < now)})
    out.sort(key=lambda a: (not a["overdue"], a["type"] not in URGENT))
    return out


class Resolve(BaseModel):
    note: str = ""


@router.post("/alerts/{handoff_id}/done")
def alert_done(handoff_id: int, body: Resolve, x_api_key: str | None = Header(default=None)):
    """Close an alert / call-back with a note (e.g. 'called 14:05, patient seeing doctor today')."""
    _auth(x_api_key)
    h = db.col("handoffs").find_one_and_update({"_id": handoff_id, "resolved": False},
                                               {"$set": {"resolved": True, "resolved_at": db.utcnow(),
                                                         "note": body.note[:500]}})
    if not h:
        raise HTTPException(404, "not found or already closed")
    audit.log(f"{h.get('type', 'alert')}_closed", phone=h["phone"], report_id=h.get("report_id"), actor="staff",
              details={"handoff_id": handoff_id, "note": body.note[:200]})
    if h.get("type") == "human" and not db.col("handoffs").find_one({"phone": h["phone"], "type": "human",
                                                                       "resolved": False}):
        db.col("patients").update_one({"_id": h["phone"]}, {"$unset": {"bot_paused_until": ""}})
    return {"ok": True}


@router.get("/deliveries")
def deliveries(x_api_key: str | None = Header(default=None), limit: int = 50):
    """Per report: how the PDF went out and what WhatsApp says happened to it."""
    _auth(x_api_key)
    out = []
    for r in db.col("reports").find({}, db.NO_PDF).sort("created_at", -1).limit(limit):
        tpl = db.col("outbox").find_one({"pdf_report_id": r["report_id"], "kind": {"$in": ["template", "document"]},
                                         "status": {"$ne": "superseded"}}, sort=[("_id", -1)]) or {}
        pat = db.col("patients").find_one({"_id": r["phone"]}, {"consent": 1}) or {}
        out.append({"report_id": r["report_id"], "masked": mask_phone(r["phone"]), "phone": r["phone"],
                    "state": r.get("state"), "via": tpl.get("kind"), "status": tpl.get("status", "not sent"),
                    "error": tpl.get("error"), "sent_at": _iso(tpl.get("created_at")),
                    "updated_at": _iso(tpl.get("updated_at")), "retries": r.get("retry_count", 0),
                    "summary_sent": bool(r.get("ready_notified")),
                    "consent": (pat.get("consent") or {}).get("status", "unknown")})
    return out


@router.get("/review")
def review_queue(x_api_key: str | None = Header(default=None), limit: int = 50):
    _auth(x_api_key)
    out = []
    for h in db.col("handoffs").find({"type": "review", "resolved": False}).sort("_id", -1).limit(limit):
        o = db.col("outbox").find_one({"_id": h.get("outbox_id")}, {"text": 1, "created_at": 1, "feedback": 1}) or {}
        q = db.col("messages").find_one({"phone": h["phone"], "direction": "in",
                                         "created_at": {"$lte": o.get("created_at") or db.utcnow()}},
                                        {"text": 1}, sort=[("_id", -1)]) or {}
        out.append({"id": h["_id"], "masked": mask_phone(h["phone"]), "phone": h["phone"], "reason": h.get("reason"),
                    "intent": h.get("intent"), "question": q.get("text", ""), "reply": o.get("text", ""),
                    "feedback": (o.get("feedback") or {}).get("emoji"), "at": _iso(h["created_at"])})
    return out


class Verdict(BaseModel):
    verdict: str          # ok | wrong | unsafe
    note: str = ""


@router.post("/review/{handoff_id}")
def review_verdict(handoff_id: int, body: Verdict, x_api_key: str | None = Header(default=None)):
    _auth(x_api_key)
    if body.verdict not in ("ok", "wrong", "unsafe"):
        raise HTTPException(422, "verdict must be ok, wrong or unsafe")
    h = db.col("handoffs").find_one_and_update({"_id": handoff_id, "type": "review"},
                                               {"$set": {"resolved": True, "verdict": body.verdict,
                                                         "note": body.note[:500], "resolved_at": db.utcnow()}})
    if not h:
        raise HTTPException(404, "not found")
    audit.log("reply_reviewed", phone=h["phone"], actor="staff",
              details={"verdict": body.verdict, "reason": h.get("reason"), "outbox_id": h.get("outbox_id")})
    return {"ok": True}


@router.get("/notifications")
def notifications(since_id: int = 0, x_api_key: str | None = Header(default=None)):
    """New urgent alerts since the last poll (the dashboard shows a browser notification for each)."""
    _auth(x_api_key)
    rows = db.col("handoffs").find({"_id": {"$gt": since_id}, "type": {"$in": list(URGENT) + ["human"]}}).sort("_id", 1)
    return [{"id": h["_id"], "type": h["type"], "masked": mask_phone(h["phone"]), "at": _iso(h["created_at"])}
            for h in rows]


@router.get("/metrics")
def metrics(x_api_key: str | None = Header(default=None), days: int = 7):
    """Quality dashboard numbers: reply outcomes, review verdicts, feedback, deliveries, AI cost."""
    _auth(x_api_key)
    since = db.utcnow() - timedelta(days=days)
    outcomes: dict[str, int] = {}
    for m in db.col("messages").find({"direction": "in", "created_at": {"$gte": since}}, {"outcome": 1, "pending_reply": 1}):
        k = m.get("outcome") or ("pending" if m.get("pending_reply") else "before_tracking")
        outcomes[k] = outcomes.get(k, 0) + 1
    verdicts: dict[str, int] = {}
    for h in db.col("handoffs").find({"type": "review", "resolved": True, "created_at": {"$gte": since}}, {"verdict": 1}):
        verdicts[h.get("verdict") or "closed"] = verdicts.get(h.get("verdict") or "closed", 0) + 1
    fb = {"up": 0, "down": 0}
    for o in db.col("outbox").find({"feedback": {"$exists": True}, "created_at": {"$gte": since}}, {"feedback": 1}):
        s = (o.get("feedback") or {}).get("score", 0)
        if s:
            fb["up" if s > 0 else "down"] += 1
    deliv: dict[str, int] = {}
    for o in db.col("outbox").find({"kind": "template", "pdf_report_id": {"$ne": None}, "created_at": {"$gte": since}},
                                   {"status": 1}):
        deliv[o["status"]] = deliv.get(o["status"], 0) + 1
    from app.ai.llm import estimate_cost
    cost = sum(estimate_cost(u.get("model", ""), u.get("prompt_tokens", 0), u.get("completion_tokens", 0))
               for u in db.col("ai_usage").find({"created_at": {"$gte": since}}))
    return {"days": days, "reply_outcomes": outcomes, "review_verdicts": verdicts, "feedback": fb,
            "report_deliveries": deliv, "ai_cost_usd": round(cost, 4),
            "open_alerts": db.col("handoffs").count_documents({"resolved": False, "type": {"$ne": "review"}}),
            "review_queue": db.col("handoffs").count_documents({"resolved": False, "type": "review"})}


@router.get("/staff", response_class=HTMLResponse)
def staff_page():
    return HTMLResponse(PAGE.read_text(encoding="utf-8"))
