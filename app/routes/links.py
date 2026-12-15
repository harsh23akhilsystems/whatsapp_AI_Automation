"""GET /r/<token>: a report PDF through a signed, expiring link (app/privacy/links.py). Every opening is audited."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from app import audit, db
from app.delivery import report_filename
from app.privacy import links

router = APIRouter()
_hits: dict[str, list[float]] = {}


@router.get("/r/{token}")
def open_report(token: str, request: Request):
    import time
    ip = request.client.host if request.client else "-"
    recent = [t for t in _hits.get(ip, []) if time.time() - t < 60][-30:]
    _hits[ip] = recent + [time.time()]
    if len(recent) >= 30:  # crude brute-force guard; tokens are HMAC-signed anyway
        raise HTTPException(429, "too many requests")
    rid = links.verify(token)
    if not rid:
        raise HTTPException(404, "This link has expired or is not valid. Please ask the lab for a new one.")
    rep = db.col("reports").find_one({"report_id": rid}, {"phone": 1, "report_date": 1, "patient_name": 1,
                                                          "erased_at": 1})
    pdf = db.load_pdf(rid) if rep and not rep.get("erased_at") else None
    if not pdf:
        raise HTTPException(404, "This report is no longer available.")
    audit.log("pdf_link_opened", phone=rep["phone"], report_id=rid, actor="link")
    name = report_filename(rep.get("report_date"), rep.get("patient_name"))
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "no-store",
                             "X-Robots-Tag": "noindex"})
