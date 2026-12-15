"""Budget, allowed numbers, and mode isolation for the WhatsApp client."""
import httpx
import pytest

from tests.conftest import doc, docs, seed_report
from app.whatsapp import client as wa
from app.whatsapp.templates import validate_payload, text_payload, template_payload, document_payload
from tests.conftest import FIXTURES

ALLOWED = "919900000001"


class Recorder:
    """httpx MockTransport that records every request."""

    def __init__(self, status: int = 200):
        self.requests: list[httpx.Request] = []
        self.status = status

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path.endswith("/media"):
            return httpx.Response(200, json={"id": "MEDIA123"})
        if self.status >= 300:
            return httpx.Response(self.status, json={"error": {"message": "bad"}})
        return httpx.Response(200, json={"messages": [{"id": f"wamid.LIVE{len(self.requests)}"}]})

    @property
    def transport(self):
        return httpx.MockTransport(self.handler)

    def message_sends(self):
        return [r for r in self.requests if r.url.path.endswith("/messages") and b'"status":"read"' not in r.content]


def explode(request):  # noqa: ANN001
    raise AssertionError(f"network call in non-live mode: {request.url}")


async def test_mock_never_calls_network():
    c = wa.WhatsAppClient(transport=httpx.MockTransport(explode))
    r1 = await c.send_text("919900000002", "hello")
    r2 = await c.send_template("919900000002", "Asha")
    rid = seed_report("919900000002", with_pdf=True)
    r3 = await c.send_document("919900000002", rid, "Report_2026-12-09.pdf", "cap")
    await c.mark_read("wamid.X")
    assert {r1.status, r2.status, r3.status} == {"sent"}
    assert all(r.mode == "mock" for r in (r1, r2, r3))
    assert len(docs("outbox")) == 3
    assert wa.budget_used() == 0


async def test_dry_run_builds_valid_payload_without_network(set_mode):
    set_mode("dry_run")
    c = wa.WhatsAppClient(transport=httpx.MockTransport(explode))
    r = await c.send_document("919900000002", seed_report("919900000002", with_pdf=True), "Report_2026-12-09.pdf", "cap")
    assert r.status == "dry_run"
    req = doc("outbox", r.outbox_id).payload["dry_run_request"]
    assert req["step1_upload_media"]["url"].endswith("/123456789/media")
    assert req["step2_send_message"]["json"]["type"] == "document"
    assert "Bearer <WHATSAPP_TOKEN>" in str(req)  # token never stored
    assert wa.budget_used() == 0


async def test_live_budget_blocks_sixth_send(set_mode):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED)
    rec = Recorder()
    c = wa.WhatsAppClient(transport=rec.transport)
    results = [await c.send_text(ALLOWED, f"msg {i}") for i in range(6)]
    assert [r.status for r in results[:5]] == ["sent"] * 5
    assert results[5].status == "dry_run" and results[5].mode == "dry_run"
    assert len(rec.message_sends()) == 5
    assert wa.budget_used() == 5 and wa.budget_remaining() == 0


async def test_budget_persists_across_clients(set_mode):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED, LIVE_MESSAGE_BUDGET="2")
    rec = Recorder()
    await wa.WhatsAppClient(transport=rec.transport).send_text(ALLOWED, "a")
    await wa.WhatsAppClient(transport=rec.transport).send_text(ALLOWED, "b")
    r = await wa.WhatsAppClient(transport=rec.transport).send_text(ALLOWED, "c")
    assert r.status == "dry_run" and len(rec.message_sends()) == 2


async def test_live_refuses_numbers_not_allowed(set_mode):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED)
    c = wa.WhatsAppClient(transport=httpx.MockTransport(explode))
    r = await c.send_text("919900000099", "hi")
    assert r.status == "blocked" and wa.budget_used() == 0


async def test_document_upload_counts_once(set_mode):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED)
    rec = Recorder()
    c = wa.WhatsAppClient(transport=rec.transport)
    r = await c.send_document(ALLOWED, seed_report(ALLOWED, with_pdf=True), "Report_x.pdf", "cap")
    assert r.status == "sent"
    assert len(rec.requests) == 2  # upload + send
    assert wa.budget_used() == 1
    body = rec.requests[1].content
    assert b'"id":"MEDIA123"' in body


async def test_rejected_send_is_refunded(set_mode):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED)
    c = wa.WhatsAppClient(transport=Recorder(status=400).transport)
    r = await c.send_text(ALLOWED, "x")
    assert r.status == "failed" and wa.budget_used() == 0


async def test_mark_read_does_not_use_budget(set_mode):
    set_mode("live", LIVE_ALLOWED_NUMBERS=ALLOWED)
    rec = Recorder()
    await wa.WhatsAppClient(transport=rec.transport).mark_read("wamid.abc")
    assert len(rec.requests) == 1 and wa.budget_used() == 0


async def test_status_updates_never_move_backwards():
    c = wa.WhatsAppClient()
    r = await c.send_text("919900000002", "hello")
    assert wa.apply_status_update(r.wa_message_id, "read")
    wa.apply_status_update(r.wa_message_id, "delivered")
    assert doc("outbox", r.outbox_id).status == "read"
    wa.apply_status_update(r.wa_message_id, "failed", "131047: Re-engagement message")
    row = doc("outbox", r.outbox_id)
    assert row.status == "failed" and "131047" in row.error


def test_payload_validation():
    validate_payload(text_payload("919900000001", "hi"))
    validate_payload(template_payload("919900000001", "A"))
    validate_payload(document_payload("919900000001", "MID", "Report_x.pdf", "c"))
    with pytest.raises(ValueError):
        validate_payload(text_payload("+91 99", "hi"))
    with pytest.raises(ValueError):
        validate_payload(text_payload("919900000001", ""))
    with pytest.raises(ValueError):
        validate_payload(text_payload("919900000001", "x" * 5000))


async def test_invalid_payload_not_sent():
    r = await wa.WhatsAppClient().send_text("919900000002", "")
    assert r.status == "failed"
