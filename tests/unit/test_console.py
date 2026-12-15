"""Lab console page: upload a PDF for a number, then see the WhatsApp conversation (mock mode only)."""


LH, AH = {"X-API-Key": "lab-key"}, {"X-API-Key": "admin-key"}
P = "919900000061"


async def test_page_and_info_are_public_without_secrets(client):
    r = await client.get("/")
    assert r.status_code == 200 and "Send to WhatsApp" in r.text
    info = (await client.get("/console/info")).json()
    assert info["mode"] == "mock" and set(info) == {"mode", "lab_name", "simulator", "ai_ready", "consent_required"}


async def test_chat_and_media_need_admin_key(client):
    for path in (f"/console/chat/{P}", "/console/media/1"):
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=LH | {"X-API-Key": "wrong"})).status_code == 401


async def test_upload_then_chat_flow(client, fake_llm, sample_pdf):
    pdf = sample_pdf.read_bytes()
    r = await client.post("/reports/ingest", headers=LH, data={"phone": P, "patient_name": "Asha"},
                          files={"pdf_file": ("r.pdf", pdf, "application/pdf")})
    assert r.status_code == 200 and r.json()["mode"] == "mock"
    await client.post("/simulator/send", json={"phone": P, "text": "Is my sugar normal?"})
    j = (await client.get(f"/console/chat/{P}", headers=AH)).json()
    assert j["patient_name"] == "Asha" and len(j["reports"]) == 1
    kinds = [(i["dir"], i["kind"]) for i in j["items"]]
    assert ("out", "template") in kinds and ("in", "text") in kinds and kinds[-1] in (("out", "text"), ("out", "interactive"))
    doc = next(i for i in j["items"] if i["kind"] == "template" and i["has_pdf"])
    m = await client.get(f"/console/media/{doc['id']}", headers=AH)
    assert m.status_code == 200 and m.content.startswith(b"%PDF")
    assert (await client.get(f"/console/chat/{P}", headers=LH | {"X-API-Key": "admin-key"})).status_code == 200


async def test_recent_list(client, fake_llm, sample_pdf):
    assert (await client.get("/console/recent")).status_code == 401
    await client.post("/reports/ingest", headers=LH, data={"phone": P, "patient_name": "Asha"},
                      files={"pdf_file": ("r.pdf", sample_pdf.read_bytes(), "application/pdf")})
    rows = (await client.get("/console/recent", headers=AH)).json()
    assert rows[0]["phone"] == P and rows[0]["name"] == "Asha" and rows[0]["questions"] == 0
    await client.post("/simulator/send", json={"phone": P, "text": "Is my sugar normal?"})
    rows = (await client.get("/console/recent", headers=AH)).json()
    assert rows[0]["questions"] == 1 and rows[0]["doc_status"] in ("sent", "delivered", "read")


async def test_upload_with_doctor_details(client, fake_llm, sample_pdf):
    from app import db

    r = await client.post("/reports/ingest", headers=LH, files={"pdf_file": ("r.pdf", sample_pdf.read_bytes(), "application/pdf")},
                          data={"phone": P, "doctor_name": "Dr. Anil Mehta", "doctor_phone": "98765 43210",
                                "hospital_name": "City Care Hospital"})
    assert r.status_code == 200
    rep = db.col("reports").find_one({"phone": P})
    assert rep["doctor_phone"] == "919876543210" and rep["hospital_name"] == "City Care Hospital"
    bad = await client.post("/reports/ingest", headers=LH, files={"pdf_file": ("r.pdf", sample_pdf.read_bytes(), "application/pdf")},
                            data={"phone": P, "doctor_phone": "12"})
    assert bad.status_code == 422
