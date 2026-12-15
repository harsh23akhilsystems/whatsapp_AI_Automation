"""WhatsApp sender with three modes and a hard live-send budget.

mock     - nothing leaves the machine; rows go to `outbox` and the console.
dry_run  - exact Meta request is built, validated and logged, never sent.
live     - really sent; only to LIVE_ALLOWED_NUMBERS and only while the
           persistent budget (LIVE_MESSAGE_BUDGET) has room. When the budget
           is exhausted the send falls back to dry_run.

Only *message sends* count toward the budget. Media uploads and read receipts
do not create a message and are not counted.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass

import httpx
from pymongo import ReturnDocument

from app import db
from app.config import settings
from app.db import utcnow
from app.infra.http import shared_client
from app.utils import mask_phone, record_error
from app.whatsapp import templates as T

log = logging.getLogger("labbot.whatsapp")

STATUS_RANK = {"pending": 0, "queued": 1, "dry_run": 1, "sent": 2, "delivered": 3, "read": 4}


@dataclass
class SendResult:
    outbox_id: int
    status: str
    mode: str
    wa_message_id: str | None = None
    error: str | None = None


# ---------------------------------------------------------------- budget ---

def _ensure_budget_row() -> None:
    db.col("counters").update_one({"_id": db.BUDGET_ID}, {"$setOnInsert": {"used": 0, "updated_at": utcnow()}},
                                  upsert=True)


def budget_used() -> int:
    _ensure_budget_row()
    row = db.col("counters").find_one({"_id": db.BUDGET_ID})
    return int(row["used"]) if row else 0


def budget_remaining() -> int:
    return max(0, settings.live_message_budget - budget_used())


def _reserve_budget() -> bool:
    """Atomically take one unit of budget. False if exhausted."""
    _ensure_budget_row()
    # single atomic document update: two concurrent sends can never both take the last unit
    doc = db.col("counters").find_one_and_update(
        {"_id": db.BUDGET_ID, "used": {"$lt": settings.live_message_budget}},
        {"$inc": {"used": 1}, "$set": {"updated_at": utcnow()}}, return_document=ReturnDocument.AFTER)
    return doc is not None


def _refund_budget() -> None:
    db.col("counters").update_one({"_id": db.BUDGET_ID, "used": {"$gt": 0}},
                                  {"$inc": {"used": -1}, "$set": {"updated_at": utcnow()}})


# ---------------------------------------------------------------- client ---

class WhatsAppClient:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        # transport injection lets tests prove mock/dry_run never touch the network
        self._transport = transport

    # -- helpers
    @property
    def mode(self) -> str:
        return settings.whatsapp_mode

    def _base(self) -> str:
        return f"{settings.whatsapp_graph_base}/{settings.whatsapp_api_version}/{settings.whatsapp_phone_number_id}"

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {settings.whatsapp_token}"}

    def _http(self) -> _Borrowed:
        """The shared pooled client (connections are reused); `async with` does not close it."""
        return _Borrowed(shared_client(self._transport, timeout=30))

    def _new_outbox(self, phone: str, kind: str, payload: dict, text_: str, pdf_report_id: str | None,
                    report_id: str | None, status: str = "queued") -> int:
        return db.insert("outbox", {"phone": phone, "kind": kind, "mode": self.mode, "status": status,
                                    "payload": payload, "text": text_, "pdf_report_id": pdf_report_id,
                                    "report_id": report_id, "wa_message_id": None, "error": None,
                                    "updated_at": utcnow()})

    def _finish(self, outbox_id: int, status: str, wa_id: str | None = None, error: str | None = None,
                payload: dict | None = None, mode: str | None = None) -> SendResult:
        upd: dict = {"status": status, "wa_message_id": wa_id, "error": error, "updated_at": utcnow()}
        if payload is not None:
            upd["payload"] = payload
        if mode:
            upd["mode"] = mode
        row = db.col("outbox").find_one_and_update({"_id": outbox_id}, {"$set": upd},
                                                   return_document=ReturnDocument.AFTER)
        return SendResult(outbox_id, status, (row or {}).get("mode", mode or ""), wa_id, error)

    # -- core
    async def _dispatch(self, phone: str, kind: str, payload: dict, text_: str,
                        pdf_report_id: str | None = None, report_id: str | None = None) -> SendResult:
        mode = self.mode
        oid = self._new_outbox(phone, kind, payload, text_, pdf_report_id, report_id)
        endpoint = f"{self._base()}/messages"

        try:
            T.validate_payload(payload)
        except ValueError as e:
            record_error("whatsapp", f"invalid {kind} payload for {mask_phone(phone)}: {e}")
            return self._finish(oid, "failed", error=f"invalid payload: {e}")

        if mode == "mock":
            wa_id = f"wamid.MOCK.{uuid.uuid4().hex[:16]}"
            preview = text_ if kind == "text" else f"<{kind}> {text_}"
            print(f"[MOCK WhatsApp -> {mask_phone(phone)}] {preview[:300]}")
            return self._finish(oid, "sent", wa_id=wa_id)

        if mode == "live":
            if phone not in settings.live_allowed_numbers:
                record_error("whatsapp", f"live send to {mask_phone(phone)} blocked: not in LIVE_ALLOWED_NUMBERS")
                return self._finish(oid, "blocked", error="number not in LIVE_ALLOWED_NUMBERS")
            if budget_remaining() <= 0:
                record_error("whatsapp", f"LIVE_MESSAGE_BUDGET ({settings.live_message_budget}) exhausted; "
                                         f"{kind} to {mask_phone(phone)} downgraded to dry_run")
                mode = "dry_run"

        if mode == "dry_run":
            return await self._dry_run(oid, kind, phone, payload, endpoint)

        # ---- live
        if kind == "document" and pdf_report_id:
            try:
                fname = (payload.get("document") or {}).get("filename") or "Report.pdf"
                media_id = await self._upload_media(pdf_report_id, fname)
            except Exception as e:  # noqa: BLE001
                record_error("whatsapp", f"media upload failed: {type(e).__name__}: {str(e)[:200]}")
                return self._finish(oid, "failed", error=f"media upload failed: {e}")
            payload = dict(payload, document=dict(payload["document"], id=media_id))
        if not _reserve_budget():  # race-safe second check
            record_error("whatsapp", "LIVE_MESSAGE_BUDGET exhausted (race); downgraded to dry_run")
            return await self._dry_run(oid, kind, phone, payload, endpoint)
        try:
            async with self._http() as http:
                r = await http.post(endpoint, json=payload, headers=self._headers())
        except httpx.ConnectError as e:
            _refund_budget()  # never reached Meta
            record_error("whatsapp", f"connect error: {e}")
            return self._finish(oid, "failed", error=str(e), payload=payload)
        except httpx.HTTPError as e:  # timeout etc: Meta may have accepted -> keep it counted
            record_error("whatsapp", f"http error (budget kept): {type(e).__name__}")
            return self._finish(oid, "failed", error=f"{type(e).__name__}: {e}", payload=payload)
        if r.status_code >= 300:
            _refund_budget()  # Meta rejected it: no message was created
            record_error("whatsapp", f"Meta API {r.status_code} for {kind} to {mask_phone(phone)}: {r.text[:300]}")
            return self._finish(oid, "failed", error=f"HTTP {r.status_code}: {r.text[:500]}", payload=payload)
        wa_id = ((r.json().get("messages") or [{}])[0]).get("id")
        log.info("LIVE %s sent to %s (budget left %d)", kind, mask_phone(phone), budget_remaining())
        return self._finish(oid, "sent", wa_id=wa_id, payload=payload)

    async def _dry_run(self, oid: int, kind: str, phone: str, payload: dict, endpoint: str) -> SendResult:
        request = {"method": "POST", "url": endpoint,
                   "headers": {"Authorization": "Bearer <WHATSAPP_TOKEN>", "Content-Type": "application/json"},
                   "json": payload}
        if kind == "document":
            request = {
                "step1_upload_media": {
                    "method": "POST", "url": f"{self._base()}/media",
                    "headers": {"Authorization": "Bearer <WHATSAPP_TOKEN>"},
                    "multipart": {"messaging_product": "whatsapp", "type": "application/pdf",
                                  "file": (payload.get("document") or {}).get("filename")},
                },
                "step2_send_message": request,
            }
        log.info("DRY_RUN %s to %s validated OK", kind, mask_phone(phone))
        return self._finish(oid, "dry_run", wa_id=f"wamid.DRYRUN.{uuid.uuid4().hex[:12]}",
                            payload={"dry_run_request": request}, mode="dry_run")

    async def _upload_media(self, report_id: str, filename: str) -> str:
        pdf = db.load_pdf(report_id)  # the PDF is stored in MongoDB with its report
        if not pdf:
            raise RuntimeError(f"no PDF stored for report {report_id}")
        async with self._http() as http:
            r = await http.post(
                f"{self._base()}/media", headers=self._headers(),
                data={"messaging_product": "whatsapp", "type": "application/pdf"},
                files={"file": (filename, pdf, "application/pdf")},
            )
        r.raise_for_status()
        return r.json()["id"]

    # -- public API
    async def send_text(self, phone: str, body: str, report_id: str | None = None) -> SendResult:
        return await self._dispatch(phone, "text", T.text_payload(phone, body), body, report_id=report_id)

    async def send_buttons(self, phone: str, body: str, buttons: list[tuple[str, str]], footer: str = "",
                           report_id: str | None = None) -> SendResult:
        p = T.buttons_payload(phone, body, buttons, footer)
        return await self._dispatch(phone, "interactive", p, body + (f"\n\n{footer}" if footer else ""),
                                    report_id=report_id)

    async def send_list(self, phone: str, body: str, button_text: str, sections: list[dict], footer: str = "",
                        report_id: str | None = None) -> SendResult:
        p = T.list_payload(phone, body, button_text, sections, footer)
        return await self._dispatch(phone, "interactive", p, body, report_id=report_id)

    async def send_template(self, phone: str, patient_name: str | None = None,
                            report_id: str | None = None, *, tests: str = "", sample_date: str = "",
                            hindi: bool = False) -> SendResult:
        p = T.template_payload(phone, patient_name, tests=tests, sample_date=sample_date, hindi=hindi)
        return await self._dispatch(phone, "template", p, f"template:{settings.report_ready_template}",
                                    report_id=report_id)

    async def send_document(self, phone: str, report_id: str, filename: str, caption: str) -> SendResult:
        """Send the PDF stored with `report_id` in MongoDB - at most once per report and phone."""
        done = pdf_already_sent(phone, report_id)
        if done:
            return SendResult(done["_id"], done["status"], done.get("mode", self.mode), done.get("wa_message_id"),
                              "already sent")
        p = T.document_payload(phone, "<MEDIA_ID_FROM_UPLOAD>", filename, caption)
        return await self._dispatch(phone, "document", p, caption, pdf_report_id=report_id, report_id=report_id)

    def queue_pending_document(self, phone: str, report_id: str, filename: str, caption: str) -> int:
        existing = db.col("outbox").find_one({"phone": phone, "kind": "document", "pdf_report_id": report_id,
                                              "status": {"$nin": ["failed", "blocked", "superseded"]}}, {"_id": 1})
        if existing:
            return existing["_id"]
        p = T.document_payload(phone, "<MEDIA_ID_FROM_UPLOAD>", filename, caption)
        return self._new_outbox(phone, "document", p, caption, report_id, report_id, status="pending")

    async def flush_pending(self, phone: str) -> list[SendResult]:
        """Send documents that were waiting for the 24h window to open."""
        pending = []
        for r in list(db.col("outbox").find({"phone": phone, "status": "pending"}).sort("_id", 1)):
            # claim each row atomically so two webhooks arriving together can't both send it
            if db.col("outbox").update_one({"_id": r["_id"], "status": "pending"},
                                           {"$set": {"status": "superseded", "updated_at": utcnow()}}).modified_count:
                pending.append((r.get("pdf_report_id"), r.get("payload") or {}, r.get("text", "")))
        results = []
        for rid, payload, caption in pending:
            filename = (payload.get("document") or {}).get("filename", "Report.pdf")
            results.append(await self.send_document(phone, rid, filename, caption))
        return results

    async def mark_read(self, wa_message_id: str, typing: bool = False) -> None:
        """Blue ticks (+ optional typing indicator). Live mode only; not a message, never uses the budget."""
        if self.mode != "live" or not wa_message_id:
            return
        try:
            async with self._http() as http:
                await http.post(f"{self._base()}/messages",
                                json=T.read_receipt_payload(wa_message_id, typing and settings.typing_indicator),
                                headers=self._headers())
        except httpx.HTTPError as e:
            log.warning("mark_read failed: %s", type(e).__name__)


class _Borrowed:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._c = client

    async def __aenter__(self) -> httpx.AsyncClient:
        return self._c

    async def __aexit__(self, *exc: object) -> None:
        return None


def pdf_already_sent(phone: str, report_id: str) -> dict | None:
    """The outbox row of this report's PDF to this phone if it was sent (or is being sent)."""
    return db.col("outbox").find_one({"phone": phone, "kind": "document", "pdf_report_id": report_id,
                                      "status": {"$in": ["queued", "sent", "delivered", "read", "dry_run"]}},
                                     {"_id": 1, "status": 1, "mode": 1, "wa_message_id": 1})


def apply_status_update(wa_message_id: str, status: str, error: str | None = None) -> bool:
    """Apply a Meta status webhook to the matching outbox row (never moves backwards)."""
    if not wa_message_id:
        return False
    row = db.col("outbox").find_one({"wa_message_id": wa_message_id})
    if row is None:
        return False
    if status == "failed":
        db.col("outbox").update_one({"_id": row["_id"]}, {"$set": {
            "status": "failed", "error": error or row.get("error"), "updated_at": utcnow()}})
    elif STATUS_RANK.get(status, -1) > STATUS_RANK.get(row.get("status"), -1):
        db.col("outbox").update_one({"_id": row["_id"]}, {"$set": {"status": status, "updated_at": utcnow()}})
    return True


_client = WhatsAppClient()


def get_client() -> WhatsAppClient:
    return _client


def set_client(c: WhatsAppClient) -> None:
    global _client
    _client = c
