"""Meta WhatsApp webhook: GET verification + POST events."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app.config import settings
from app.conversation import process_payload
from app.utils import record_error

router = APIRouter()
log = logging.getLogger("labbot.webhook")


def sign(body: bytes, secret: str) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify_signature(body: bytes, header: str | None) -> bool:
    secret = settings.whatsapp_app_secret
    if not secret or not header:
        return False
    return hmac.compare_digest(sign(body, secret), header.strip())


@router.get("/webhook")
async def verify(hub_mode: str | None = Query(None, alias="hub.mode"),
                 hub_token: str | None = Query(None, alias="hub.verify_token"),
                 hub_challenge: str | None = Query(None, alias="hub.challenge")):
    if hub_mode == "subscribe" and hub_token and hmac.compare_digest(hub_token, settings.whatsapp_verify_token):
        return PlainTextResponse(hub_challenge or "")
    raise HTTPException(status_code=403, detail="verification failed")


@router.post("/webhook")
async def receive(request: Request):
    body = await request.body()
    if settings.whatsapp_mode != "mock":
        if not settings.whatsapp_app_secret:
            record_error("webhook", "WHATSAPP_APP_SECRET not set: rejecting unsigned webhook")
            raise HTTPException(403, "signature verification not configured")
        if not verify_signature(body, request.headers.get("x-hub-signature-256")):
            record_error("webhook", "invalid X-Hub-Signature-256")
            raise HTTPException(403, "invalid signature")
    try:
        payload = json.loads(body or b"{}")
    except json.JSONDecodeError:
        raise HTTPException(400, "invalid JSON") from None
    # claim + enqueue only (milliseconds); the turn worker answers. Meta retries if we are slow.
    phones = await process_payload(payload)
    if settings.queue_inline:  # tests / simulator: wait for the answer before returning
        from app.infra.queue import get_queue
        for phone in set(phones):
            await get_queue().drain(phone)
    return {"status": "ok"}
