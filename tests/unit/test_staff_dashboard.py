"""Staff dashboard API: inbox ordering, alerts + call-backs, delivery status, review queue, notifications."""
from __future__ import annotations

from datetime import timedelta

from app import db, flow
from app.safety import critical, review
from app.whatsapp.client import apply_status_update
from tests.conftest import seed_report

AH = {"X-API-Key": "admin-key"}
P1, P2 = "919900000601", "919900000602"


async def test_dashboard_page_and_auth(client):
    r = await client.get("/admin")
    assert r.status_code == 200 and "Staff" in r.text and "textContent" in r.text
    for path in ("/admin/inbox", "/admin/alerts", "/admin/deliveries", "/admin/review", "/admin/metrics",
                 "/admin/notifications"):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=AH)).status_code == 200


async def test_inbox_puts_urgent_chats_first_and_masks_numbers(client, fake_llm):
    seed_report(P1)
    seed_report(P2)
    await client.post("/simulator/send", json={"phone": P1, "text": "hi"})
    await client.post("/simulator/send", json={"phone": P2, "text": "I have chest pain"})
    await client.post("/simulator/send", json={"phone": P1, "text": "thanks"})  # P1 is the most recent
    rows = (await client.get("/admin/inbox", headers=AH)).json()
    assert rows[0]["phone"] == P2 and "emergency" in rows[0]["alerts"] and rows[0]["urgent"]
    assert rows[0]["masked"] != P2 and "*" in rows[0]["masked"]


async def test_callback_done_with_note_is_audited(client):
    db.insert("handoffs", {"phone": P1, "type": "callback", "report_id": "R-1", "resolved": False,
                           "due_at": db.utcnow() - timedelta(minutes=5), "reason": "Call the patient: critical Potassium"})
    alerts = (await client.get("/admin/alerts", headers=AH)).json()
    assert alerts[0]["type"] == "callback" and alerts[0]["overdue"]
    r = await client.post(f"/admin/alerts/{alerts[0]['id']}/done", headers=AH, json={"note": "called 14:05"})
    assert r.status_code == 200
    assert db.col("audit_log").find_one({"action": "callback_closed", "actor": "staff", "details.note": "called 14:05"})
    assert (await client.post(f"/admin/alerts/{alerts[0]['id']}/done", headers=AH, json={})).status_code == 404


async def test_overdue_callback_escalates_once():
    db.insert("handoffs", {"phone": P1, "type": "callback", "report_id": "R-1", "resolved": False,
                           "due_at": db.utcnow() - timedelta(minutes=1), "reason": "Call"})
    assert await critical.escalate_overdue() == 1
    assert await critical.escalate_overdue() == 0
    assert db.col("handoffs").find_one({"type": "callback_overdue", "report_id": "R-1"})


async def test_delivery_status_tracked_per_report(client, fake_llm):
    seed_report(P1, report_id="R-D", with_pdf=True)
    await flow.deliver_on_ready("R-D")
    row = db.col("outbox").find_one({"kind": "template"})
    for st in ("delivered", "read"):
        apply_status_update(row["wa_message_id"], st)
    (d,) = [x for x in (await client.get("/admin/deliveries", headers=AH)).json() if x["report_id"] == "R-D"]
    assert d["via"] == "template" and d["status"] == "read" and d["masked"] != P1


async def test_review_queue_verdict(client):
    o = db.insert("outbox", {"phone": P1, "kind": "text", "text": "Your LDL is 185 mg/dL.", "status": "sent"})
    hid = review.queue(P1, "random_sample", outbox_id=o, intent="get_value")
    (item,) = (await client.get("/admin/review", headers=AH)).json()
    assert item["reply"] == "Your LDL is 185 mg/dL." and item["reason"] == "random_sample"
    assert (await client.post(f"/admin/review/{hid}", headers=AH, json={"verdict": "maybe"})).status_code == 422
    assert (await client.post(f"/admin/review/{hid}", headers=AH, json={"verdict": "wrong", "note": "unit"})).status_code == 200
    assert (await client.get("/admin/review", headers=AH)).json() == []
    m = (await client.get("/admin/metrics", headers=AH)).json()
    assert m["review_verdicts"] == {"wrong": 1}


async def test_notifications_since_id(client, fake_llm):
    seed_report(P1)
    await client.post("/simulator/send", json={"phone": P1, "text": "I have chest pain"})
    n = (await client.get("/admin/notifications?since_id=0", headers=AH)).json()
    assert [x["type"] for x in n] == ["emergency"]
    assert (await client.get(f"/admin/notifications?since_id={n[-1]['id']}", headers=AH)).json() == []


async def test_take_over_and_return_to_bot(client, fake_llm):
    seed_report(P1)
    await client.post(f"/admin/conversations/{P1}/reply", headers=AH, json={"text": "Hello, this is Priya from the lab."})
    r = await client.post("/simulator/send", json={"phone": P1, "text": "is my sugar ok"})
    assert r.json()["outbox"] == []  # staff have the chat
    assert db.col("messages").find_one({"phone": P1, "direction": "in"}, sort=[("_id", -1)])["outcome"] == "staff"
    await client.post(f"/admin/conversations/{P1}/release", headers=AH)
    r = await client.post("/simulator/send", json={"phone": P1, "text": "is my sugar ok"})
    assert r.json()["outbox"]
    assert db.col("audit_log").find_one({"phone": P1, "action": "staff_replied"})
