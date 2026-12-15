"""End-to-end: ingest -> template + pending PDF -> patient replies -> PDF + answer."""
from datetime import timedelta

from app import db
from app.db import utcnow
from tests.conftest import FIXTURES, docs

H = {"X-API-Key": "lab-key"}
P = "919900000031"


async def _ingest(client, phone=P, fixture="cbc_report.pdf", rid="RPT-T1", **extra):
    with open(FIXTURES / fixture, "rb") as fh:
        return await client.post("/reports/ingest", headers=H,
                                 data={"phone": phone, "patient_name": "Kavita", "report_id": rid,
                                       "report_date": "2026-12-09", **extra},
                                 files={"pdf_file": (fixture, fh, "application/pdf")})


def _outs(phone=P):
    return [(o.kind, o.status) for o in docs("outbox", {"phone": phone})]


async def test_auth_and_validation(client):
    r = await client.post("/reports/ingest", json={"phone": P, "report_json": {"tests": []}})
    assert r.status_code == 401
    r = await client.post("/reports/ingest", headers=H, json={"phone": "+91 12", "report_json": {"tests": []}})
    assert r.status_code == 422
    r = await client.post("/reports/ingest", headers=H, json={"phone": P})
    assert r.status_code == 422


async def test_ingest_pdf_closed_window_then_reply_flushes(client):
    r = await _ingest(client)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["mode"] == "mock" and body["parse_status"] == "rule_based" and body["tests_found"] == 10
    assert body["delivery_status"] == "template:sent"  # PDF inside the template, at once
    assert _outs() == [("template", "sent")]
    tpl = db.col("outbox").find_one({"kind": "template"})["payload"]["template"]
    header = tpl["components"][0]["parameters"][0]["document"]
    assert tpl["name"] == "report_ready_v1" and header["filename"].startswith("TestLab_Report_")  # LAB_NAME=Test Lab
    (rep,) = docs("reports", {"report_id": "RPT-T1"})
    assert bytes(rep.pdf).startswith(b"%PDF") and rep.pdf_size == len(rep.pdf) and "Hemoglobin" in rep.raw_text

    r = await client.post("/simulator/send", json={"phone": P, "text": "hi"})
    out = r.json()["outbox"]
    assert [o["kind"] for o in out] == ["interactive"]  # "hi" -> the summary is the answer
    assert "is ready" in out[0]["text"] and "🟢" in out[0]["text"]


async def test_ingest_open_window_sends_document_directly(client):
    db.col("patients").insert_one({"_id": P, "name": None, "last_inbound_at": utcnow() - timedelta(hours=2),
                                   "created_at": utcnow()})
    r = await _ingest(client)
    assert r.json()["delivery_status"] == "template:sent,summary:sent"
    assert _outs() == [("template", "sent"), ("interactive", "sent")]
    r2 = await client.post("/simulator/send", json={"phone": P, "text": "Get my report"})
    assert [o["kind"] for o in r2.json()["outbox"]] == ["interactive"]  # PDF is never sent twice
    assert "already in this chat" in r2.json()["outbox"][0]["text"]


async def test_expired_window_uses_template(client):
    db.col("patients").insert_one({"_id": P, "name": None, "last_inbound_at": utcnow() - timedelta(hours=25),
                                   "created_at": utcnow()})
    r = await _ingest(client)
    assert r.json()["delivery_status"].startswith("template:")


async def test_duplicate_report_id(client):
    assert (await _ingest(client)).status_code == 200
    assert (await _ingest(client)).status_code == 409


async def test_report_json_ingest(client):
    r = await client.post("/reports/ingest", headers=H, json={
        "phone": P, "report_id": "J1", "report_date": "2026-12-01",
        "report_json": {"tests": [{"test": "Hemoglobin", "value": "10.1", "unit": "g/dL",
                                   "reference_range": "12 - 15"}]}})
    assert r.status_code == 200, r.text
    assert r.json()["parse_status"] == "ok"
    (rep,) = docs("reports", {"report_id": "J1"})
    assert rep.structured["tests"][0]["flag"] == "low" and "10.1" in rep.raw_text


async def test_rejects_non_pdf(client):
    r = await client.post("/reports/ingest", headers=H, data={"phone": P},
                          files={"pdf_file": ("x.pdf", b"hello", "application/pdf")})
    assert r.status_code == 422

