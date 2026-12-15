"""Builders + validators for WhatsApp Cloud API message payloads."""
from __future__ import annotations

from app.config import settings
from app.utils import is_valid_phone

MAX_TEXT = 4096
MAX_CAPTION = 1024
MAX_INTERACTIVE_BODY = 1024
MAX_BUTTONS, MAX_BUTTON_TITLE = 3, 20
MAX_ROWS, MAX_ROW_TITLE, MAX_ROW_DESC, MAX_SECTION_TITLE, MAX_LIST_BUTTON = 10, 24, 72, 24, 20


def _cut(s: str, n: int) -> str:
    s = (s or "").strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def buttons_payload(to: str, body: str, buttons: list[tuple[str, str]], footer: str = "") -> dict:
    """Reply buttons: max 3, title <= 20 chars, id <= 256."""
    inter: dict = {"type": "button", "body": {"text": _cut(body, MAX_INTERACTIVE_BODY)},
                   "action": {"buttons": [{"type": "reply", "reply": {"id": bid[:256], "title": _cut(title, MAX_BUTTON_TITLE)}}
                                          for bid, title in buttons[:MAX_BUTTONS]]}}
    if footer:
        inter["footer"] = {"text": _cut(footer, 60)}
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
            "type": "interactive", "interactive": inter}


def list_payload(to: str, body: str, button_text: str, sections: list[dict], footer: str = "") -> dict:
    """List message: max 10 rows in total; row title <= 24, description <= 72, section title <= 24."""
    out_sections, left = [], MAX_ROWS
    for sec in sections:
        rows = [{"id": r["id"][:200], "title": _cut(r["title"], MAX_ROW_TITLE),
                 **({"description": _cut(r["description"], MAX_ROW_DESC)} if r.get("description") else {})}
                for r in sec.get("rows", [])[:left]]
        if rows:
            out_sections.append({"title": _cut(sec.get("title", ""), MAX_SECTION_TITLE), "rows": rows})
            left -= len(rows)
        if left <= 0:
            break
    inter: dict = {"type": "list", "body": {"text": _cut(body, MAX_INTERACTIVE_BODY)},
                   "action": {"button": _cut(button_text, MAX_LIST_BUTTON), "sections": out_sections}}
    if footer:
        inter["footer"] = {"text": _cut(footer, 60)}
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
            "type": "interactive", "interactive": inter}


def text_payload(to: str, body: str) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "text",
        "text": {"preview_url": False, "body": body},
    }


def template_payload(to: str, patient_name: str | None = None, *, tests: str = "", sample_date: str = "",
                     hindi: bool = False, name: str = "") -> dict:
    """Text-only template (the configured fallback, REPORT_FALLBACK_TEMPLATE). TEMPLATE_PARAMS lists what fills
    {{1}}, {{2}}, ... e.g. "name,tests,date"."""
    lang = settings.template_language_hi if (hindi and settings.template_language_hi) else settings.template_language
    tpl: dict = {"name": name or settings.report_fallback_template or settings.report_ready_template,
                 "language": {"code": lang}}
    names = [p.strip() for p in settings.template_params.split(",") if p.strip()]
    if not names and settings.template_has_name_param:
        names = ["name"]
    values = {"name": (patient_name or "there")[:60], "tests": (tests or "your tests")[:60],
              "date": (sample_date or "-")[:30]}
    if names:
        tpl["components"] = [{"type": "body", "parameters": [{"type": "text", "text": values.get(n, "-")}
                                                            for n in names]}]
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
            "type": "template", "template": tpl}


def report_template_payload(to: str, *, first_name: str, sample_date: str, report_id: str, filename: str,
                            lang: str = "en", media_id: str = "<MEDIA_ID_FROM_UPLOAD>") -> dict:
    """report_ready_v1: the PDF in the DOCUMENT header, {{1}} first name, {{2}} sample date, {{3}} report ID,
    quick replies "Explain my report" (payload summary) and "Talk to the lab" (payload talk_lab)."""
    code = settings.template_language_hi if lang == "hi" and settings.template_language_hi else settings.template_language
    comps: list[dict] = []
    if settings.report_template_document:
        comps.append({"type": "header", "parameters": [
            {"type": "document", "document": {"id": media_id, "filename": filename}}]})
    comps.append({"type": "body", "parameters": [{"type": "text", "text": _cut(v, 60) or "-"}
                                                 for v in (first_name, sample_date, report_id)]})
    for i, payload in enumerate(("summary", "talk_lab")):
        comps.append({"type": "button", "sub_type": "quick_reply", "index": str(i),
                      "parameters": [{"type": "payload", "payload": payload}]})
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to, "type": "template",
            "template": {"name": settings.report_ready_template, "language": {"code": code}, "components": comps}}


def template_document(p: dict) -> dict | None:
    """The DOCUMENT header parameter of a template payload, if any."""
    for c in (p.get("template") or {}).get("components") or []:
        if c.get("type") == "header":
            for prm in c.get("parameters") or []:
                if prm.get("type") == "document":
                    return prm["document"]
    return None


def document_payload(to: str, media_id: str, filename: str, caption: str) -> dict:
    return {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to,
        "type": "document",
        "document": {"id": media_id, "filename": filename, "caption": caption[:MAX_CAPTION]},
    }


def interactive_view(payload: dict | None) -> dict:
    """Buttons / list rows of a sent interactive payload, for the console and simulator."""
    it = (payload or {}).get("interactive") or {}
    act = it.get("action") or {}
    if it.get("type") == "button":
        return {"buttons": [{"id": b["reply"]["id"], "title": b["reply"]["title"]} for b in act.get("buttons", [])]}
    if it.get("type") == "list":
        return {"list": {"button": act.get("button", ""),
                         "rows": [r for s in act.get("sections", []) for r in s.get("rows", [])]}}
    return {}


def read_receipt_payload(message_id: str, typing: bool = False) -> dict:
    p: dict = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}
    if typing:  # shows "typing..." until our reply arrives (or ~25 s)
        p["typing_indicator"] = {"type": "text"}
    return p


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
        doc = template_document(p)
        if doc is not None and not str(doc.get("filename", "")).lower().endswith(".pdf"):
            raise ValueError("template document header filename should end with .pdf")
    elif t == "document":
        doc = p.get("document") or {}
        if not (doc.get("id") or doc.get("link")):
            raise ValueError("document.id or document.link is required")
        if not str(doc.get("filename", "")).lower().endswith(".pdf"):
            raise ValueError("document.filename should end with .pdf")
        if len(doc.get("caption", "")) > MAX_CAPTION:
            raise ValueError("document.caption too long")
    elif t == "interactive":
        it = p.get("interactive") or {}
        body = (it.get("body") or {}).get("text", "")
        if not body or len(body) > MAX_INTERACTIVE_BODY:
            raise ValueError(f"interactive.body must be 1..{MAX_INTERACTIVE_BODY} chars")
        if it.get("type") == "button":
            bs = (it.get("action") or {}).get("buttons") or []
            if not 1 <= len(bs) <= MAX_BUTTONS or any(len(b["reply"]["title"]) > MAX_BUTTON_TITLE for b in bs):
                raise ValueError("1-3 buttons with titles of max 20 chars")
            if len({b["reply"]["id"] for b in bs}) != len(bs):
                raise ValueError("button ids must be unique")
        elif it.get("type") == "list":
            secs = (it.get("action") or {}).get("sections") or []
            rows = [r for s in secs for r in s.get("rows", [])]
            if not 1 <= len(rows) <= MAX_ROWS or any(len(r["title"]) > MAX_ROW_TITLE for r in rows):
                raise ValueError("1-10 list rows with titles of max 24 chars")
            if len({r["id"] for r in rows}) != len(rows):
                raise ValueError("list row ids must be unique")
        else:
            raise ValueError("interactive.type must be button or list")
    else:
        raise ValueError(f"unsupported type {t!r}")
