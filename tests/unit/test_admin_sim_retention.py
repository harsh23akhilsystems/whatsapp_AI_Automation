from datetime import timedelta

from app import db
from app.retention import cleanup
from app.utils import mask_phone
from tests.conftest import seed_report

AH = {"X-API-Key": "admin-key"}
P = "919900000041"


async def test_admin_requires_key(client):
    for path in ("/admin/status", f"/admin/conversations/{P}", "/admin/handoffs"):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers={"X-API-Key": "wrong"})).status_code == 401


async def test_admin_status(client):
    r = await client.get("/admin/status", headers=AH)
    s = r.json()
    assert s["mode"] == "mock"
    assert s["live_budget"] == {"limit": 5, "used": 0, "remaining": 5}
    assert s["live_allowed_numbers"] == ["91******0001"]


async def test_admin_conversation_and_handoffs(client, fake_llm):
    seed_report(P)
    fake_llm.responder = lambda m, p: {"reply": "A team member will contact you.", "handoff": True,
                                       "language": "en", "used_tests": []}
    await client.post("/simulator/send", json={"phone": P, "text": "please connect me to someone"})
    conv = (await client.get(f"/admin/conversations/{P}", headers=AH)).json()
    assert len(conv["messages"]) == 2 and conv["reports"][0]["tests"] == 10
    hs = (await client.get("/admin/handoffs", headers=AH)).json()
    assert hs and hs[0]["phone"] == P
    assert (await client.get("/admin", headers=AH)).status_code == 200


async def test_simulator_page_and_disabled_in_live(client, set_mode):
    assert (await client.get("/simulator")).status_code == 200
    set_mode("live")
    assert (await client.get("/simulator")).status_code == 403
    assert (await client.post("/simulator/send", json={"phone": P, "text": "x"})).status_code == 403


async def test_simulator_send_returns_reply(client):
    r = await client.post("/simulator/send", json={"phone": "919900000018", "text": "my report?"})
    assert "couldn't find a report" in r.json()["reply"]


def test_retention_deletes_old_data():
    seed_report(P)
    from app.ai.memory import save_message

    save_message(P, "in", "old message")
    old = db.col("reports").find_one()["created_at"] - timedelta(days=40)
    db.col("reports").update_many({}, {"$set": {"created_at": old}})
    db.col("messages").update_many({}, {"$set": {"created_at": old}})
    counts = cleanup(30)
    assert counts["reports"] == 1 and counts["messages"] == 1
    assert db.col("reports").count_documents({}) == 0


def test_mask_phone():
    assert mask_phone("919876543210") == "91******3210"


def test_insert_recovers_when_counter_is_behind():
    from app import db

    for i in (1, 2, 3, 4):
        db.col("ai_usage").insert_one({"_id": i, "model": "x"})
    db.col("counters").delete_one({"_id": "ai_usage"})  # counter lost, like after a rename
    new_id = db.insert("ai_usage", {"model": "y"})
    assert new_id == 5 and db.col("ai_usage").count_documents({}) == 5
