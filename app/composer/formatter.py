"""Merge the handlers' replies for one turn into one WhatsApp answer (text + at most one set of
buttons or one list). Contacts, disclaimer and splitting are applied by answer._finalize."""
from __future__ import annotations

from app.domain.models import Reply


def merge(replies: list[Reply]) -> Reply:
    replies = [r for r in replies if not r.silent]
    if not replies:
        return Reply("", silent=True)
    if len(replies) == 1:
        return replies[0]
    pdf = next((r.send_pdf for r in replies if r.send_pdf), None)
    texts = [r.text.strip() for r in replies if r.text.strip()]
    lst = next((r for r in replies if r.sections), None)
    btns = next((r.buttons for r in reversed(replies) if r.buttons), [])
    esc = next((r for r in replies if r.escalation != "none"), None)
    return Reply("\n\n".join(texts), [] if lst else btns[:3], lst.list_button if lst else "",
                 lst.sections if lst else [],
                 used_tests=list(dict.fromkeys(t for r in replies for t in r.used_tests)),
                 events=[e for r in replies for e in r.events], intent="+".join(r.intent for r in replies),
                 from_llm=any(r.from_llm for r in replies), escalation=esc.escalation if esc else "none",
                 escalation_reason=esc.escalation_reason if esc else "none", handoff=any(r.handoff for r in replies),
                 send_pdf=pdf)
