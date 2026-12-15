"""Builders + validators for WhatsApp Cloud API message payloads."""
from __future__ import annotations

from app.config import settings
from app.utils import is_valid_phone

MAX_TEXT = 4096
MAX_CAPTION = 1024


def text_payload(to: str, body: str) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": body},
    }


def template_payload(to: str, patient_name: str | None = None) -> dict:
    tpl: dict = {"name": settings.report_ready_template, "language": {"code": settings.template_language}}
    if settings.template_has_name_param and patient_name:
        tpl["components"] = [{"type": "body", "parameters": [{"type": "text", "text": patient_name[:60]}]}]
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
            "type": "template", "template": tpl}


def document_payload(to: str, media_id: str, filename: str, caption: str) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "document",
        "document": {"id": media_id, "filename": filename, "caption": caption[:MAX_CAPTION]},
    }


def read_receipt_payload(message_id: str) -> dict:
    return {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}


def validate_payload(p: dict) -> None:
    """Raise ValueError if the payload would be rejected by the Cloud API."""
    if p.get("messaging_product") != "whatsapp":
        raise ValueError("messaging_product must be 'whatsapp'")
    if not is_valid_phone(str(p.get("to", ""))):
        raise ValueError("'to' must be E.164 digits without '+'")
    t = p.get("type")
    if t == "text":
        body = (p.get("text") or {}).get("body", "")
        if not body or len(body) > MAX_TEXT:
            raise ValueError(f"text.body must be 1..{MAX_TEXT} chars")
    elif t == "template":
        tpl = p.get("template") or {}
        if not tpl.get("name") or not (tpl.get("language") or {}).get("code"):
            raise ValueError("template.name and template.language.code are required")
    elif t == "document":
        doc = p.get("document") or {}
        if not (doc.get("id") or doc.get("link")):
            raise ValueError("document.id or document.link is required")
        if not str(doc.get("filename", "")).lower().endswith(".pdf"):
            raise ValueError("document.filename should end with .pdf")
        if len(doc.get("caption", "")) > MAX_CAPTION:
            raise ValueError("document.caption too long")
    else:
        raise ValueError(f"unsupported type {t!r}")
