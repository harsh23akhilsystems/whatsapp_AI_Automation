"""Shared test fixtures.

Every test runs with WHATSAPP_MODE=mock, no Anthropic key, an in-memory MongoDB (mongomock),
a FakeLLM, and real sockets blocked - so the suite can never reach Meta or Anthropic.
"""
from __future__ import annotations

import os
import socket
from pathlib import Path

# Must be set before `app` is imported (explicit values beat any local .env).
os.environ.update({
    "WHATSAPP_MODE": "mock", "ANTHROPIC_API_KEY": "", "WHATSAPP_APP_SECRET": "", "WHATSAPP_TOKEN": "test-token",
    "WHATSAPP_PHONE_NUMBER_ID": "123456789", "LIVE_MESSAGE_BUDGET": "5", "LIVE_ALLOWED_NUMBERS": "919900000001",
    "LAB_API_KEY": "lab-key", "ADMIN_API_KEY": "admin-key", "LAB_NAME": "Test Lab", "EMERGENCY_NUMBER": "112", "MAX_REPLY_CHARS": "600",
    "SIMULATOR_ENABLED": "true", "PROMPT_VERSION": "v6", "QUEUE_INLINE": "true", "CONSENT_REQUIRED": "false", "REPORT_READY_TEMPLATE": "report_ready_v1", "TEMPLATE_LANGUAGE": "en",
    "TEMPLATE_LANGUAGE_HI": "hi", "REPORT_FALLBACK_TEMPLATE": "", "REPORT_TEMPLATE_DOCUMENT": "true",
    "OFFICE_HOURS": "00:00-23:59", "OFFICE_DAYS": "Mon-Sun", "DEBOUNCE_MS": "0", "WHATSAPP_VERIFY_TOKEN": "verify-me",
})

import httpx  # noqa: E402
import mongomock  # noqa: E402
import pytest  # noqa: E402
from bson.binary import Binary  # noqa: E402

from app import db  # noqa: E402
from app.ai import llm as llm_mod  # noqa: E402
from app.config import reload_settings  # noqa: E402
from app.whatsapp import client as wa  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "reports"


class FakeLLM:
    """Programmable stand-in for Claude. `responder(messages, purpose)` returns a dict."""

    def __init__(self, responder=None):
        self.calls: list[dict] = []
        self.responder = responder or self.default
        self.router = lambda messages: {}

    def sent(self, purpose="answer"):
        """Messages of every call with this purpose (the question router is a separate call: "route")."""
        return [c["messages"] for c in self.calls if c["purpose"] == purpose]

    @staticmethod
    def default(messages, purpose):
        if purpose == "medicine_check":
            return {"recommends_medicine": False}
        return {"reply": "Your report looks fine. Please discuss it with your doctor.", "handoff": False,
                "language": "en", "used_tests": []}

    async def chat_json(self, messages, *, purpose, model=None, phone=None, max_tokens=16000, effort=None,
                        schema=None, cache=False, timeout=None):
        self.calls.append({"messages": messages, "purpose": purpose, "phone": phone})
        # responders written for answers don't know the router: it then behaves as "no opinion"
        out = self.router(messages) if purpose == "route" else self.responder(messages, purpose)
        if isinstance(out, Exception):
            raise out
        return out


_real_connect = socket.socket.connect


def _blocked_connect(self, address):  # noqa: ANN001
    raise RuntimeError(f"Network access blocked in tests: {address!r}")


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", _blocked_connect)
    for k, v in {"WHATSAPP_MODE": "mock", "ANTHROPIC_API_KEY": "", "WHATSAPP_APP_SECRET": ""}.items():
        monkeypatch.setenv(k, v)
    reload_settings()
    db.configure(client=mongomock.MongoClient(), name="test")  # in-memory MongoDB, fresh per test
    db.init_db()
    fake = FakeLLM()
    llm_mod.set_llm(fake)
    wa.set_client(wa.WhatsAppClient())
    yield fake


@pytest.fixture
def fake_llm(isolated_env) -> FakeLLM:
    return isolated_env


@pytest.fixture
def set_mode(monkeypatch):
    def _set(mode: str, **extra: str):
        monkeypatch.setenv("WHATSAPP_MODE", mode)
        for k, v in extra.items():
            monkeypatch.setenv(k, v)
        reload_settings()
    return _set


@pytest.fixture
async def client():
    from app.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


@pytest.fixture
def sample_pdf() -> Path:
    p = FIXTURES / "cbc_report.pdf"
    if not p.exists():
        from scripts.make_sample_pdfs import main

        main(FIXTURES)
    return p


def seed_report(phone: str, fixture: str = "cbc_report.pdf", report_id: str | None = None,
                report_date: str = "2026-12-09", name: str = "Test Patient", with_pdf: bool = False) -> str:
    """Insert a report directly (rule-based parse, no delivery)."""
    from app.reports.extract import code_summary, extract_pdf, rule_based_parse

    text, tables = extract_pdf(FIXTURES / fixture)
    tests = rule_based_parse(tables)
    rid = report_id or f"R-{phone[-4:]}-{fixture[:6]}"
    db.col("patients").update_one({"_id": phone}, {"$setOnInsert": {"name": name, "last_inbound_at": None,
                                                                    "created_at": db.utcnow()}}, upsert=True)
    db.insert("reports", {"report_id": rid, "phone": phone, "patient_name": name, "report_date": report_date,
                          "raw_text": text, "structured": {"tests": tests, "summary": code_summary(tests)},
                          "parse_status": "rule_based",
                          "pdf": Binary((FIXTURES / fixture).read_bytes()) if with_pdf else None})
    return rid


def docs(collection: str, query: dict | None = None) -> list:
    """Documents as attribute objects (row.text, row.id), oldest first."""
    from types import SimpleNamespace

    return [SimpleNamespace(**{**d, "id": d["_id"]}) for d in db.col(collection).find(query or {}).sort("_id", 1)]


def doc(collection: str, _id) -> object | None:  # noqa: ANN001
    found = docs(collection, {"_id": _id})
    return found[0] if found else None
