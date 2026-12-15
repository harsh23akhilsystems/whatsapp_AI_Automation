"""Builders for real-format Meta webhook payloads (used by the simulator and tests)."""
from __future__ import annotations

import time
import uuid

from app.config import settings


def _envelope(value: dict) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [{
            "id": settings.whatsapp_business_account_id or "WABA_ID",
            "changes": [{"value": {
                "messaging_product": "whatsapp",
                "metadata": {"display_phone_number": "15550000000",
                             "phone_number_id": settings.whatsapp_phone_number_id or "PHONE_NUMBER_ID"},
                **value,
            }, "field": "messages"}],
        }],
    }


def new_wamid() -> str:
    return "wamid.SIM." + uuid.uuid4().hex.upper()[:24]


def inbound_message(phone: str, text: str | None = None, msg_type: str = "text", name: str = "Test User",
                    wamid: str | None = None, reply_id: str = "", reply_kind: str = "button") -> dict:
    msg: dict = {"from": phone, "id": wamid or new_wamid(), "timestamp": str(int(time.time())), "type": msg_type}
    if msg_type == "interactive":  # the patient tapped a reply button or a list row
        key = "list_reply" if reply_kind == "list" else "button_reply"
        msg["interactive"] = {"type": key, key: {"id": reply_id, "title": text or ""}}
    elif msg_type == "button":  # a quick-reply button on a template message
        msg["button"] = {"payload": reply_id, "text": text or ""}
    elif msg_type == "text":
        msg["text"] = {"body": text or ""}
    elif msg_type == "image":
        msg["image"] = {"mime_type": "image/jpeg", "sha256": "SIMULATED", "id": "MEDIA_SIM_1",
                        **({"caption": text} if text else {})}
    elif msg_type == "audio":
        msg["audio"] = {"mime_type": "audio/ogg; codecs=opus", "sha256": "SIMULATED", "id": "MEDIA_SIM_2", "voice": True}
    elif msg_type == "document":
        msg["document"] = {"mime_type": "application/pdf", "filename": "x.pdf", "sha256": "SIMULATED", "id": "MEDIA_SIM_3"}
    elif msg_type == "sticker":
        msg["sticker"] = {"mime_type": "image/webp", "sha256": "SIMULATED", "id": "MEDIA_SIM_4", "animated": False}
    elif msg_type == "location":
        msg["location"] = {"latitude": 28.61, "longitude": 77.21, "name": "Somewhere"}
    elif msg_type == "video":
        msg["video"] = {"mime_type": "video/mp4", "sha256": "SIMULATED", "id": "MEDIA_SIM_5"}
    return _envelope({"contacts": [{"profile": {"name": name}, "wa_id": phone}], "messages": [msg]})


def status_update(wamid: str, status: str, phone: str, error: dict | None = None) -> dict:
    st: dict = {"id": wamid, "status": status, "timestamp": str(int(time.time())), "recipient_id": phone}
    if error:
        st["errors"] = [error]
    return _envelope({"statuses": [st]})
