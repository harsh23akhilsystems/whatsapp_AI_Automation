"""Phase 4: every question about the report gets a direct, correct answer; one inbound -> one reply.

Replays the live transcript (hii / See summary / See all tests / how many total test in it) and checks the
fixes: no duplicate greeting, a full grouped summary, the full test list in one step, a direct count answer,
no generic dump, fewer buttons, and no greeting with an invalid stored name.
"""
from app import db, flow
from app.config import reload_settings
from app.utils import usable_first_name

PH = "919900000044"


def row(test, value, unit, ref, section):
    return {"test": test, "value": value, "unit": unit, "reference_range": ref, "flag": "unknown", "section": section}


# 15 tests: 6 normal, 4 slightly out (yellow), 5 need attention (red), like the live report
TESTS = [row("Fasting Blood Sugar", "156", "mg/dL", "70 - 100", "Diabetes"),
         row("Post Prandial Blood Sugar", "238", "mg/dL", "70 - 140", "Diabetes"),
         row("HbA1c", "8.1", "%", "4.0 - 5.6", "Diabetes"),
         row("Estimated Average Glucose", "186", "mg/dL", "68 - 117", "Diabetes"),
         row("Vitamin D 25 Hydroxy", "14.2", "ng/mL", "30 - 100", "Vitamins"),
         row("Vitamin B12", "190", "pg/mL", "211 - 911", "Vitamins"),
         row("Hemoglobin", "12.6", "g/dL", "13.0 - 17.0", "Blood"),
         row("Total Cholesterol", "212", "mg/dL", "< 200", "Lipid"),
         row("Triglycerides", "162", "mg/dL", "< 150", "Lipid"),
         row("HDL Cholesterol", "45", "mg/dL", "> 40", "Lipid"),
         row("TSH", "2.1", "uIU/mL", "0.27 - 4.20", "Thyroid"),
         row("Creatinine", "0.9", "mg/dL", "0.7 - 1.3", "Kidney"),
         row("Urea", "28", "mg/dL", "15 - 40", "Kidney"),
         row("SGPT (ALT)", "31", "U/L", "< 50", "Liver"),
         row("SGOT (AST)", "28", "U/L", "< 40", "Liver")]


def seed(name="Tytyty", tests=TESTS, rid="RPT-P4", phone=PH):
    raw = "\n".join(f"{t['test']} {t['value']} {t['unit']} {t['reference_range']}" for t in tests)
    db.col("patients").update_one({"_id": phone}, {"$setOnInsert": {"name": name, "last_inbound_at": None,
                                                                    "created_at": db.utcnow()}}, upsert=True)
    db.insert("reports", {"report_id": rid, "phone": phone, "patient_name": name, "report_date": "2026-12-15",
                          "raw_text": raw, "structured": {"tests": tests}, "parse_status": "ok",
                          "extraction": {"status": "completed", "total_pages": 2, "processed_pages": 2},
                          "pdf": b"%PDF-1.4 x", "pdf_size": 10})
    return rid


def hello_world(monkeypatch):
    monkeypatch.setenv("REPORT_READY_TEMPLATE", "hello_world")
    monkeypatch.setenv("TEMPLATE_LANGUAGE", "en_US")
    monkeypatch.setenv("REPORT_TEMPLATE_DOCUMENT", "false")
    reload_settings()


class Chat:
    """Simulator driver: say() returns the bot messages produced by one inbound message."""

    def __init__(self, client, phone=PH):
        self.client, self.phone, self.seen = client, phone, 0

    async def say(self, text, rid="", kind="button"):
        body = {"phone": self.phone, "text": text}
        if rid:
            body |= {"type": "interactive", "reply_id": rid, "reply_kind": kind}
        r = await self.client.post("/simulator/send", json=body)
        assert r.status_code == 200, r.text
        rows = list(db.col("outbox").find({"phone": self.phone}).sort("_id", 1))
        new, self.seen = rows[self.seen:], len(rows)
        return [Msg(o) for o in new]


class Msg:
    def __init__(self, o):
        self.kind, p = o["kind"], o["payload"]
        self.buttons, self.rows, self.text = [], [], ""
        if self.kind == "text":
            self.text = p["text"]["body"]
        elif self.kind == "interactive":
            i = p["interactive"]
            self.text = i["body"]["text"]
            act = i.get("action", {})
            self.buttons = [b["reply"]["id"] for b in act.get("buttons", [])]
            self.rows = [r["id"] for s in act.get("sections", []) for r in s["rows"]]

    def __repr__(self):
        return f"<{self.kind} {self.text[:60]!r} {self.buttons or self.rows}>"


def replies(msgs):
    """Bot messages that answer the patient (not the report delivery itself)."""
    return [m for m in msgs if m.kind not in ("template", "document")]


# ------------------------------------------------------------ bug 1 + 6 ---

def test_invalid_stored_names_are_not_used():
    for bad in ("Tytyty", "test", "Patient", "a", "R2D2", "Xyz", "Aaaa", "Ababab", "123"):
        assert usable_first_name(bad) == "", bad
    for good, first in (("Rahul Sharma", "Rahul"), ("MR. RAHUL SHARMA", "Rahul"), ("Dr. Priya K", "Priya"),
                        ("Om", "Om"), ("Nana", "Nana"), ("राहुल", "राहुल")):
        assert usable_first_name(good) == first


async def test_hii_after_delivery_gets_one_reply_with_no_name(client, fake_llm, monkeypatch):
    hello_world(monkeypatch)
    seed()
    await flow.deliver_on_ready("RPT-P4")
    chat = Chat(client)
    msgs = await chat.say("hii")
    ans = replies(msgs)
    assert len(ans) == 1, ans  # the summary card only: no second, generic greeting
    assert ans[0].text.startswith("Hi 👋 Your report") and "Tytyty" not in ans[0].text
    assert not fake_llm.calls  # a greeting never needs the AI


async def test_greeting_soon_after_the_card_gets_nothing_extra(client, fake_llm):
    seed(name="Rahul Sharma")
    await flow.deliver_on_ready("RPT-P4")  # report_ready_v1: the PDF travels in the template
    chat = Chat(client)
    msgs = await chat.say("Explain my report", rid="summary")  # template tap: the card is the answer
    assert len(replies(msgs)) == 1 and replies(msgs)[0].text.startswith("Hi Rahul 👋")
    assert replies(await chat.say("hello")) == []  # card was the last message, < 2 minutes ago
    thanks = replies(await chat.say("thanks"))  # a thank-you still gets one short reply
    assert len(thanks) == 1 and "welcome" in thanks[0].text
