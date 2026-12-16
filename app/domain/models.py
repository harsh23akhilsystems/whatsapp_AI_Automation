"""Typed models shared by understanding, handlers and the composer."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Match:
    """A test (code) or a group the patient referred to, with how it was found."""
    target: str          # "test:<report test name>" or "group:<group key>"
    score: float         # 0..1
    layer: str           # alias | fuzzy | semantic | llm | context | tap
    span: str = ""       # the words in the message that matched


@dataclass
class Question:
    intent: str
    tests: list[str] = field(default_factory=list)    # report test names, in the order mentioned
    group: str = ""                                    # a whole panel ("lipid", "liver", ...)
    raw: str = ""
    arg: str = ""                                      # extra argument (list category, units target, ...)
    ambiguous: list[str] = field(default_factory=list)  # equally likely tests -> ask which one
    from_context: bool = False
    missing: list[str] = field(default_factory=list)  # named tests NOT in this report
    unread: list[str] = field(default_factory=list)   # words the rules did not understand


@dataclass
class Understanding:
    language: str                    # en | hi | hinglish | other
    script_name: str                 # "" or e.g. "Tamil" for other Indian scripts
    questions: list[Question]
    refers_to_previous: bool = False


@dataclass
class Reply:
    """One handler's answer. The composer merges several into WhatsApp messages."""
    text: str
    buttons: list[tuple[str, str]] = field(default_factory=list)
    list_button: str = ""
    sections: list[dict] = field(default_factory=list)
    used_tests: list[str] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    intent: str = ""
    from_llm: bool = False
    escalation: str = "none"
    escalation_reason: str = "none"
    handoff: bool = False
    send_pdf: str | None = None
    silent: bool = False
    source: str = ""                 # LLM answer_source (none = off-topic)
    report_date: str = ""            # the report this answer is about, if not the open one ("12 Dec 2026")


@dataclass
class TurnContext:
    """Everything a handler may need, loaded once per turn (in parallel)."""
    phone: str
    text: str
    interactive_id: str
    lang: str
    script_name: str
    inbound_id: int | None
    report: dict
    older: list[dict]
    tests: list[dict]                       # assessed tests (status, severity, previous, code, group)
    recent_texts: list[str]
    focus: dict[str, Any]                   # {"tests": [...], "intent": "...", "group": "..."} from the last turn
    extra: dict[str, Any] = field(default_factory=dict)

    def test(self, name: str) -> dict | None:
        return next((t for t in self.tests if t["test"] == name), None)
