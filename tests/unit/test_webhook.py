import json


from app.ai.answer import MEDIA_REPLY
from tests.conftest import docs
from app.routes.webhook import sign
from app.whatsapp.sim_payloads import inbound_message, status_update
from tests.conftest import seed_report

P = "919900000021"


async def test_verify_ok(client):
    r = await client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verify-me",
                                             "hub.challenge": "12345"})
    assert r.status_code == 200 and r.text == "12345"


async def test_verify_bad_token(client):
    r = await client.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "nope",
                                             "hub.challenge": "1"})
    assert r.status_code == 403


async def test_signature_required_outside_mock(client, set_mode):
    set_mode("dry_run", WHATSAPP_APP_SECRET="s3cret")
    body = json.dumps(inbound_message(P, "hi")).encode()
    r = await client.post("/webhook", content=body)
    assert r.status_code == 403
    r = await client.post("/webhook", content=body, headers={"x-hub-signature-256": "sha256=deadbeef"})
    assert r.status_code == 403
    r = await client.post("/webhook", content=body, headers={"x-hub-signature-256": sign(body, "s3cret")})
    assert r.status_code == 200


async def test_signature_rejected_when_secret_missing(client, set_mode):
    set_mode("dry_run")
    r = await client.post("/webhook", json=inbound_message(P, "hi"))
    assert r.status_code == 403


def _outs(phone):
    return docs("outbox", {"phone": phone})


async def test_text_message_answered(client, fake_llm):
    seed_report(P)
    fake_llm.responder = lambda m, p: {"reply": "Your Hemoglobin is 11.2 g/dL, low.", "handoff": False,
                                       "language": "en", "used_tests": ["Hemoglobin"]}
    r = await client.post("/webhook", json=inbound_message(P, "hemoglobin?"))
    assert r.status_code == 200
    outs = _outs(P)
    assert len(outs) == 1 and "11.2" in outs[0].text and outs[0].kind == "interactive"  # card + buttons


async def test_duplicate_message_ignored(client, fake_llm):
    seed_report(P)
    payload = inbound_message(P, "why is my hemoglobin low")
    await client.post("/webhook", json=payload)
    await client.post("/webhook", json=payload)  # Meta retry
    assert len(_outs(P)) == 1
    assert len(fake_llm.calls) == 1


async def test_media_gets_polite_reply(client, fake_llm):
    for t in ("image", "audio", "sticker", "location", "document", "video"):
        await client.post("/webhook", json=inbound_message(P, None, msg_type=t))
    outs = _outs(P)
    assert len(outs) == 6 and all(o.text == MEDIA_REPLY for o in outs)
    assert not fake_llm.calls


async def test_status_update(client):
    seed_report(P)
    await client.post("/webhook", json=inbound_message(P, "hi"))
    wamid = _outs(P)[0].wa_message_id
    await client.post("/webhook", json=status_update(wamid, "delivered", P))
    assert _outs(P)[0].status == "delivered"
    await client.post("/webhook", json=status_update(wamid, "read", P))
    assert _outs(P)[0].status == "read"


async def test_bad_payload_does_not_crash(client):
    r = await client.post("/webhook", json={"entry": [{"changes": [{"value": {"messages": [{"from": "x"}]}}]}]})
    assert r.status_code == 200
    r = await client.post("/webhook", content=b"not json")
    assert r.status_code == 400


async def test_messages_logged_in_memory(client):
    seed_report(P)
    await client.post("/webhook", json=inbound_message(P, "hi there"))
    msgs = docs("messages", {"phone": P})
    assert [m.direction for m in msgs] == ["in", "out"]
