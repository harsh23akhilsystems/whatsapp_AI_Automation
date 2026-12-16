"""The upgraded assistant end to end (mock WhatsApp, fake LLM, no network, no cost).

Includes a replay of the real problem transcript: a picture-based report, questions while it was still
being read, "what is this", "list all the test", "vitamin d ka btao", a re-upload of the same PDF.
"""
import re
from datetime import timedelta

from bson.binary import Binary

from app import db, flow
from app.ai import postprocess as P
from app.ai.answer import answer_message
from app.whatsapp import templates as T
from tests.conftest import FIXTURES, seed_report

PH = "919900000071"
LH = {"X-API-Key": "lab-key"}


def row(test, value, unit, ref, section=""):
    return {"test": test, "value": value, "unit": unit, "reference_range": ref, "flag": "unknown", "section": section}


CURRENT = [row("Vitamin D 25 Hydroxy", "50.70", "nmol/L", "75.00 - 250.00"),
           row("Vitamin D 25 - Hydroxy Serum", "50.70", "nmol/L", "75.00 - 250.00"),  # same test, other page
           row("Vitamin B12", "408", "pg/mL", "211 - 911"),
           row("TSH Ultrasensitive", "13.40", "uIU/mL", "0.27 - 4.20"),
           row("LDL Cholesterol Direct", "184", "mg/dL", "< 100"),
           row("Cholesterol Total", "212", "mg/dL", "< 200"),
           row("HbA1c", "5.4", "%", "4.0 - 5.6"),
           row("Hemoglobin", "14.1", "g/dL", "13.0 - 17.0"),
           row("Creatinine", "0.9", "mg/dL", "0.7 - 1.3"),
           row("ALT (SGPT)", "31", "U/L", "< 50")]
OLDER = [row("Vitamin D 25 Hydroxy", "18.20", "nmol/L", "75.00 - 250.00")]


def seed_picture_report(rid="RPT-REAL", status="processing", tests=None):
    pdf = (FIXTURES / "cbc_report.pdf").read_bytes()
    db.insert("reports", {"report_id": "RPT-OLD", "phone": PH, "patient_name": "MR. RAHUL SHARMA",
                          "report_date": "2026-06-10", "raw_text": "", "structured": {"tests": OLDER},
                          "extraction": {"status": "completed", "total_pages": 18},
                          "created_at": db.utcnow() - timedelta(days=180)})
    db.insert("reports", {"report_id": rid, "phone": PH, "patient_name": "MR. RAHUL SHARMA",
                          "report_date": "2026-12-09", "raw_text": "", "structured": {"tests": tests or []},
                          "pdf": Binary(pdf), "pdf_size": len(pdf), "pdf_sha256": "abc",
                          "extraction": {"status": status, "total_pages": 18, "processed_pages": 0}})


def finish_reading(rid="RPT-REAL"):
    raw = "\n".join(f"{t['test']} {t['value']} {t['unit']} {t['reference_range']}" for t in CURRENT)
    db.col("reports").update_one({"report_id": rid}, {"$set": {
        "structured": {"tests": CURRENT}, "raw_text": raw, "parse_status": "ok",
        "extraction": {"status": "completed", "total_pages": 18, "processed_pages": 18}}})


def outbox(phone=PH):
    return list(db.col("outbox").find({"phone": phone}).sort("_id", 1))


async def say(client, text, **kw):
    r = await client.post("/simulator/send", json={"phone": PH, "text": text, **kw})
    assert r.status_code == 200, r.text
    return r.json()["outbox"]


BANNED = re.compile(r"\bpages?\b|\bpdf\b|attached|parsing|extract|18 pages|ask (it )?again|try again|"
                    r"only page numbers|could not be read|pushti|samanya|santulit|sevan", re.I)


def explain(messages, purpose):
    """Fake LLM: a short, casual explanation in the requested language; never repeats the card numbers."""
    user = messages[-1]["content"]
    if "Hinglish" in user:
        return {"reply": "Vitamin D haddiyon aur immunity ke liye zaroori hai. Level abhi bhi normal se kam hai, "
                         "lekin pichli baar se behtar hua hai 👍 (page 5)\n\n*Tip:* Roz subah 15-20 minute dhoop "
                         "lijiye. Kripya doctor se pushti karein.",
                "handoff": False, "language": "hinglish", "used_tests": ["Vitamin D 25 Hydroxy"],
                "can_answer": True, "answer_source": "patient_report", "escalation_reason": "none"}
    return {"reply": "Vitamin D keeps bones and immunity strong. Yours is still below the normal range but much "
                     "better than last time 👍\n\n*Tip:* 15-20 minutes of morning sunlight daily helps.",
            "handoff": False, "language": "en", "used_tests": ["Vitamin D 25 Hydroxy"], "can_answer": True,
            "answer_source": "patient_report", "escalation_reason": "none"}


# ------------------------------------------------------- transcript replay ---

def dump_transcript():
    """pytest -s prints the replayed conversation (used for the before/after write-up)."""
    msgs = list(db.col("messages").find({"phone": PH}).sort("_id", 1))
    print("\n==== TRANSCRIPT ====")
    for m in msgs:
        who = "PATIENT" if m["direction"] == "in" else "BOT"
        print(f"--- {who}: {m['text']}")

async def test_transcript_replay_before_after(client, fake_llm):
    fake_llm.responder = explain
    seed_picture_report()

    # 1. while the report is still being read: one friendly note, no internals, nothing else
    o1 = await say(client, "what is this")
    assert [o["kind"] for o in o1] == ["text"] and "Give me a moment" in o1[0]["text"]
    assert await say(client, "hello??") == []  # no repeated "still being read" spam

    # 2. reading finishes -> template with the PDF + summary card + automatic answer to "what is this"
    finish_reading()
    assert (await flow.deliver_on_ready("RPT-REAL")).startswith("template:sent,summary:sent")
    sent = outbox()[1:]
    assert [o["kind"] for o in sent] == ["template", "interactive", "interactive"]
    assert sent[0]["pdf_report_id"] == "RPT-REAL"  # the PDF travels inside the template
    ready, answer = sent[1]["text"], sent[2]["text"]
    assert ready.startswith("Hi Rahul 👋 Your report from 9 Dec is ready.") and "• 9 tests done" in ready
    assert "🟢" in ready and "🔴" in ready and ready.count("not a diagnosis") == 1
    assert "This is your health checkup report from Test Lab" in answer and "Vitamins (1)" in answer
    assert "*TSH Ultrasensitive*: 13.40" in answer  # out-of-range values straight from the report

    # 3. "list all the test" -> every test grouped by section, with a menu to open one
    o3 = await say(client, "list all the test")
    assert o3[0]["kind"] == "interactive" and o3[0]["ui"]["list"]["rows"]
    titles = [r["title"] for r in o3[0]["ui"]["list"]["rows"]]
    assert "Vitamin B12" in titles and "_Vitamins_" in o3[0]["text"] and len(titles) <= 10

    # 4. tap Vitamins -> tap the Vitamin D row -> value card + explanation
    o4 = await say(client, "Vitamins (2)", type="interactive", reply_id="cat:Vitamins", reply_kind="list")
    rows = o4[0]["ui"]["list"]["rows"]
    assert {r["title"] for r in rows} == {"Vitamin D 25 Hydroxy", "Vitamin B12"}
    o5 = await say(client, "Vitamin D 25 Hydroxy", type="interactive", reply_id="test:Vitamin D 25 Hydroxy",
                    reply_kind="list")
    assert "Your value: *50.70 nmol/L*" in o5[0]["text"] and "18.20 → 50.70 ⬆️" in o5[0]["text"]

    # 5. casual Hinglish -> casual Hinglish (card in Hinglish, shuddh words + page refs cleaned)
    o6 = await say(client, "vitamin d ka btao")
    t6 = o6[0]["text"]
    assert "Aapki value: *50.70 nmol/L*" in t6 and "Pichli baar (10 Jun): 18.20 → 50.70 ⬆️" in t6
    assert "pushti" not in t6.lower() and "page" not in t6.lower()

    # 6. same PDF uploaded again -> no second PDF
    pdf = (FIXTURES / "cbc_report.pdf").read_bytes()
    db.col("reports").update_one({"report_id": "RPT-REAL"}, {"$set": {"pdf_sha256": __import__("hashlib").sha256(pdf).hexdigest()}})
    r = await client.post("/reports/ingest", headers=LH, data={"phone": PH},
                          files={"pdf_file": ("r.pdf", pdf, "application/pdf")})
    assert r.json()["delivery_status"] == "duplicate_upload"

    # whole conversation: one PDF, one disclaimer, no internal words, every message <= ~700 chars
    allout = outbox()
    dump_transcript()
    assert sum(o["kind"] in ("document", "template") and o.get("pdf_report_id") == "RPT-REAL" for o in allout) == 1
    assert sum("not a diagnosis" in o.get("text", "") for o in allout) == 1
    for o in allout:
        if o["kind"] in ("text", "interactive"):
            assert not BANNED.search(o["text"]), o["text"]
            assert len(o["text"]) <= 950
            T.validate_payload(o["payload"])  # every interactive payload is valid for the Cloud API


# --------------------------------------------------------------- languages ---

async def test_devanagari_question_gets_hindi_card_and_reply(fake_llm):
    seed_picture_report(status="completed", tests=CURRENT)
    finish_reading()
    fake_llm.responder = lambda m, p: {"reply": "विटामिन D हड्डियों के लिए ज़रूरी है। आपका लेवल अभी थोड़ा कम है।",
                                       "handoff": False, "language": "hi", "used_tests": ["Vitamin D 25 Hydroxy"],
                                       "can_answer": True, "answer_source": "patient_report",
                                       "escalation_reason": "none"}
    ans = await answer_message(PH, "मेरा विटामिन डी कैसा है?")
    assert ans.language == "hi" and "आपकी वैल्यू: *50.70 nmol/L*" in ans.reply and "विटामिन D" in ans.reply
    assert "REPLY LANGUAGE: simple spoken Hindi" in fake_llm.calls[-1]["messages"][-1]["content"]


async def test_other_indian_script_is_answered_in_that_script(fake_llm):
    seed_picture_report(status="completed", tests=CURRENT)
    finish_reading()
    fake_llm.responder = lambda m, p: {"reply": "உங்கள் அறிக்கை நன்றாக உள்ளது.", "handoff": False, "language": "other",
                                       "used_tests": [], "can_answer": True, "answer_source": "patient_report",
                                       "escalation_reason": "none"}
    await answer_message(PH, "என் அறிக்கை எப்படி உள்ளது?")
    assert "REPLY LANGUAGE: Tamil" in fake_llm.calls[-1]["messages"][-1]["content"]


# ----------------------------------------------------- safety and handoff ---

async def test_critical_value_alerts_lab_and_advises_today(fake_llm):
    seed_report(PH, report_id="RPT-C")
    db.col("reports").update_one({"report_id": "RPT-C"}, {"$set": {"structured.tests": [
        row("Potassium", "6.9", "mmol/L", "3.5 - 5.1"), row("Sodium", "139", "mmol/L", "136 - 145")]}})
    fake_llm.responder = lambda m, p: {"reply": "Potassium helps your heart and muscles work. Yours is high.",
                                       "handoff": False, "language": "en", "used_tests": ["Potassium"],
                                       "can_answer": True, "answer_source": "patient_report",
                                       "escalation_reason": "none"}
    ans = await answer_message(PH, "what about potassium")
    assert "🔴" in ans.reply and "speak to a doctor today" in ans.reply and "critical_nudge" in ans.events
    assert db.col("handoffs").find_one({"phone": PH, "type": "critical_value", "resolved": False})


async def test_emergency_gets_112_and_staff_alert_without_llm(fake_llm):
    seed_report(PH)
    ans = await answer_message(PH, "I have severe chest pain and can't breathe")
    assert "112" in ans.reply and not fake_llm.calls
    assert db.col("handoffs").find_one({"phone": PH, "type": "emergency"})


async def test_talk_to_lab_keeps_bot_answering_until_staff_take_over(client, fake_llm):
    seed_report(PH)
    fake_llm.responder = lambda m, p: {"reply": "Your HbA1c is in the normal range.", "handoff": False,
                                       "language": "en", "used_tests": [], "can_answer": True,
                                       "answer_source": "patient_report", "escalation_reason": "none"}
    out = await say(client, "Talk to the lab", type="interactive", reply_id="talk_lab")
    assert "team" in out[0]["text"] and db.col("handoffs").find_one({"phone": PH, "type": "human"})
    assert "bot_paused_until" not in db.col("patients").find_one({"_id": PH})
    assert await say(client, "is my sugar ok?")  # "meanwhile, ask me anything" must be true
    ah = {"X-API-Key": "admin-key"}
    r = await client.post(f"/admin/conversations/{PH}/reply", headers=ah, json={"text": "Hi, this is Neha from the lab."})
    assert r.status_code == 200 and r.json()["bot_paused"]
    assert await say(client, "ok thanks neha") == []  # staff are talking: the bot stays quiet
    assert "112" in (await say(client, "chest pain, can't breathe"))[0]["text"]  # emergencies always answered
    assert (await client.post(f"/admin/conversations/{PH}/release", headers=ah)).status_code == 200
    assert await say(client, "is my sugar ok?")


async def test_test_not_in_report_and_off_topic(fake_llm):
    seed_report(PH)
    fake_llm.responder = lambda m, p: {"reply": "Haha, I can't predict that 🙂 But I can help with your report!",
                                       "handoff": False, "language": "en", "used_tests": [], "can_answer": True,
                                       "answer_source": "none", "escalation_reason": "none"}
    off = await answer_message(PH, "who will win the cricket match today?")
    assert off.buttons == [] and off.escalation == "none"  # a short reply needs no menu
    fake_llm.responder = lambda m, p: {"reply": "Vitamin D was not part of this report. Your blood count is in it.",
                                       "handoff": False, "language": "en", "used_tests": [], "can_answer": True,
                                       "answer_source": "patient_report", "escalation_reason": "missing_value"}
    miss = await answer_message(PH, "what is my vitamin d level")
    assert "not part of this report" in miss.reply and "ng/mL" not in miss.reply
    assert "Contact:" not in miss.reply  # nothing verified configured -> no contact block at all


async def test_code_built_intents_need_no_llm(fake_llm):
    seed_report(PH)
    for text, intent in (("what is this", "report_overview"), ("out of range tests", "out_of_range_list"),
                         ("list all the test", "list_tests"), ("hi", "greeting_thanks"), ("thanks", "greeting_thanks"),
                         ("home collection timings?", "lab_services"), ("mera hemoglobin kitna hai", "get_value"),
                         ("is my hemoglobin normal", "is_normal"), ("hemoglobin ki normal range", "reference_range"),
                         ("kaunsi dawai lu", "medicine_question"), ("kis doctor ko dikhau", "which_doctor"),
                         ("diet tips", "diet_lifestyle"), ("compare with last report", "trend")):
        ans = await answer_message(PH, text)
        assert ans.intent == intent, text
    assert not fake_llm.calls


# ------------------------------------------- PDF exactly once, auto answer ---

async def test_pdf_sent_exactly_once_even_if_ready_fires_twice(fake_llm):
    seed_picture_report(status="completed", tests=CURRENT)
    finish_reading()
    db.col("patients").update_one({"_id": PH}, {"$set": {"last_inbound_at": db.utcnow()}}, upsert=True)
    await flow.deliver_on_ready("RPT-REAL")
    await flow.deliver_on_ready("RPT-REAL")  # e.g. a reprocess or a retry
    kinds = [o["kind"] for o in outbox()]
    assert kinds.count("template") == 1 and kinds.count("interactive") == 1 and "document" not in kinds


async def test_needs_review_alerts_staff_and_tells_patient_politely(fake_llm):
    seed_picture_report(status="failed")
    db.col("patients").update_one({"_id": PH}, {"$set": {"last_inbound_at": db.utcnow()}}, upsert=True)
    await flow.deliver_on_ready("RPT-REAL")
    texts = [o["text"] for o in outbox() if o["kind"] == "text"]
    assert any("team is reviewing your report" in t for t in texts)
    assert db.col("handoffs").find_one({"type": "needs_review", "report_id": "RPT-REAL"})
    assert db.col("reports").find_one({"report_id": "RPT-REAL"})["state"] == "needs_review"


async def test_template_with_pdf_at_once_then_summary_on_explain_tap(client, fake_llm):
    seed_picture_report(status="completed", tests=CURRENT)
    finish_reading()
    assert (await flow.deliver_on_ready("RPT-REAL")) == "template:sent"  # no waiting for the patient
    assert await flow.deliver_on_ready("RPT-REAL") == "template:already_sent"
    assert not db.col("outbox").find_one({"status": "pending"})
    out = await say(client, "Explain my report", type="button", reply_id="summary")
    assert [o["kind"] for o in out] == ["interactive"] and "is ready" in out[0]["text"]  # the summary card, once
    assert "document" not in [o["kind"] for o in outbox()]


# --------------------------------------------------------- post-processing ---

def test_postprocess_strips_pages_internal_and_shuddh_words():
    t = ("Your lab results are on other pages. Your *Vitamin D* is 50.7 nmol/L (see page 5). It is low.\n"
         "Samanya tip: santulit aahar aur dhoop ka sevan madadgar hai. Kripya doctor se pushti karein.")
    out = P.clean(t, "hinglish")
    assert "page" not in out.lower() and "50.7" in out
    assert not re.search(r"samanya|santulit|sevan|kripya|pushti|madadgar", out, re.I)


def test_split_long_reply_into_whatsapp_sized_messages():
    parts = P.split_messages(("Para one sentence. " * 30 + "\n\n") * 4)
    assert 1 < len(parts) <= 3 and all(len(p) <= 700 for p in parts)


def test_interactive_payload_limits():
    p = T.buttons_payload("919900000071", "Pick one", [("a", "A very very long button title"), ("b", "B"),
                                                       ("c", "C"), ("d", "D")])
    T.validate_payload(p)
    bs = p["interactive"]["action"]["buttons"]
    assert len(bs) == 3 and all(len(b["reply"]["title"]) <= 20 for b in bs)
    rows = [{"id": f"r{i}", "title": f"Row {i}"} for i in range(14)]
    lp = T.list_payload("919900000071", "Pick", "View", [{"title": "All", "rows": rows}])
    T.validate_payload(lp)
    assert sum(len(s["rows"]) for s in lp["interactive"]["action"]["sections"]) == 10
