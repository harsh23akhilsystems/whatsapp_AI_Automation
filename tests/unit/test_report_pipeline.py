"""Whole-document reading pipeline (app/reports/pipeline.py) with synthetic PDFs.

Claude is replaced by `FakeReader`, which knows what is printed on each page (the ground truth the PDF
was drawn from) and answers the way the real model is instructed to. These tests therefore prove the
pipeline's own logic - every page accounted for, page numbers, validation, batching, retries, status,
background processing, retrieval and patient isolation - not the real model's reading accuracy.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re

import pytest
from PIL import Image

from app import db
from app.ai.answer import answer_message
from app.ai.llm import LLMError
from app.reports import pipeline
from tests.conftest import FakeLLM
from tests.pdf_factory import build_pdf

LH = {"X-API-Key": "lab-key"}
AH = {"X-API-Key": "admin-key"}
A, B = "919900000041", "919900000042"


def row(test, value, unit="", ref="", flag="none"):
    return {"test": test, "value": value, "unit": unit, "ref": ref, "flag": flag}


def line(r: dict) -> str:
    return f"{r['test']} | {r['value']} | {r['unit']} | {r['ref']} | {'' if r['flag'] == 'none' else r['flag']}"


class FakeReader:
    """Fake Claude. `truth[page]` = {"kind": results|other_content|blank|unreadable, "rows": [...]}"""

    def __init__(self, truth: dict[int, dict] | None = None, fail_first: int = 0, fail_always: bool = False):
        self.truth = truth or {}
        self.fail_first = fail_first
        self.fail_always = fail_always
        self.vision_pages: list[list[int]] = []
        self.image_sizes: list[tuple[int, int]] = []

    def __call__(self, messages, purpose):
        if purpose == "page_vision":
            if self.fail_always:
                return LLMError("API error 529: overloaded")
            if self.fail_first:
                self.fail_first -= 1
                return LLMError("connection/timeout: APITimeoutError")
            content = messages[1]["content"]
            nos = [int(re.match(r"Page (\d+):", b["text"]).group(1)) for b in content
                   if b["type"] == "text" and re.match(r"Page \d+:", b["text"])]
            for b in content:
                if b["type"] == "image":
                    assert b["source"]["media_type"] == "image/jpeg"
                    self.image_sizes.append(Image.open(io.BytesIO(base64.b64decode(b["source"]["data"]))).size)
            self.vision_pages.append(nos)
            out = []
            for n in nos:
                t = self.truth.get(n, {"kind": "other_content", "rows": []})
                rows = t.get("rows", [])
                text = t.get("text") or ("" if t["kind"] in ("blank", "unreadable") else
                                         "\n".join(["Synthetic Lab"] + [line(r) for r in rows]))
                out.append({"page": n, "page_kind": t["kind"], "text": text, "tests": [
                    {"test": r["test"], "section": "", "value": r["value"], "unit": r["unit"],
                     "reference_range": r["ref"], "flag": r["flag"], "unclear": r.get("unclear", False)}
                    for r in t.get("extra_rows", rows)]})
            return {"pages": out}
        if purpose == "normalise":
            body = messages[1]["content"]
            tests = []
            for m in re.finditer(r"=== Page (\d+) ===\n(.*?)(?=\n\n=== Page|\n</report_pages>)", body, re.S):
                for ln in m.group(2).splitlines():
                    parts = [p.strip() for p in ln.split("|")]
                    if len(parts) == 5 and parts[1]:
                        tests.append({"test": parts[0], "section": "", "value": parts[1], "unit": parts[2],
                                      "reference_range": parts[3], "flag": parts[4] or "none", "unclear": False,
                                      "source_page": int(m.group(1))})
            return {"tests": tests}
        return FakeLLM.default(messages, purpose)


@pytest.fixture
def ai_on(set_mode, monkeypatch):
    set_mode("mock", ANTHROPIC_API_KEY="test-key", PDF_TO_LLM="true")  # the optional "AI reads the pages" mode

    async def no_sleep(_):
        return None
    monkeypatch.setattr(pipeline.asyncio, "sleep", no_sleep)  # retry backoff


async def read(pdf: bytes):
    return await pipeline.extract_report(pdf, phone=A, report_id="T")


# ------------------------------------------------------------ 18 pages ---

CBC = [row("Hemoglobin", "11.2", "g/dL", "13.0 - 17.0", "low"), row("WBC Count", "7,800", "/cumm", "4000 - 11000"),
       row("Platelet Count", "1,50,000", "/cumm", "150000 - 410000")]
DETAIL = {3: [row("Fasting Glucose", "126", "mg/dL", "70 - 100", "high")],
          4: [row("HbA1c", "6.8", "%", "4.0 - 5.6", "high")],
          5: [row("Total Cholesterol", "212", "mg/dL", "< 200", "high")],
          6: [row("LDL Cholesterol", "141.0", "mg/dL", "< 100", "high")],
          7: [row("HDL Cholesterol", "38", "mg/dL", "> 40", "low")],
          8: [row("Triglycerides", "180", "mg/dL", "< 150", "high")],
          9: [row("TSH", "13.4", "uIU/mL", "0.27 - 4.20", "high")],
          10: [row("Vitamin D", "18.5", "ng/mL", "30 - 100", "low")],
          11: [row("Vitamin B12", "245", "pg/mL", "211 - 911")],
          12: [row("Creatinine", "0.90", "mg/dL", "0.7 - 1.3")],
          13: [row("Urea", "28", "mg/dL", "17 - 43")],
          14: [row("SGPT (ALT)", "52", "U/L", "< 45", "high")],
          15: [row("SGOT (AST)", "40", "U/L", "< 35", "high")],
          16: [row("Uric Acid", "6.1", "mg/dL", "3.5 - 7.2")]}


def eighteen_page_truth() -> dict[int, dict]:
    truth = {1: {"kind": "other_content", "rows": [], "text": "Smart Lab Intelligence - Health Report - Cover"},
             2: {"kind": "results", "rows": CBC}}
    for n, rows in DETAIL.items():
        truth[n] = {"kind": "results", "rows": rows}
    truth[17] = {"kind": "results", "rows": [row("Hemoglobin", "11.2", "g/dL", "", "low")],
                 "text": "Hemoglobin gauge: 11.2 g/dL marked LOW\nHemoglobin | 11.2 | g/dL |  | low"}
    truth[18] = {"kind": "other_content", "rows": [], "text": "Thank you. Contact the lab for questions."}
    return truth


def eighteen_page_pdf(truth) -> bytes:
    return build_pdf([{"kind": "image", "lines": [line(r) for r in truth[n].get("rows", [])] or ["cover"]}
                      for n in range(1, 19)])


async def test_18_page_picture_report_reads_every_page(fake_llm, ai_on):
    truth = eighteen_page_truth()
    pdf = eighteen_page_pdf(truth)
    reader = FakeReader(truth)
    fake_llm.responder = reader
    ex, text = await read(pdf)

    assert ex.status == "completed" and ex.total_pages == 18 and ex.processed_pages == 18
    assert [p.page for p in ex.pages] == list(range(1, 19)) and all(p.method == "vision" for p in ex.pages)
    assert sorted(n for batch in reader.vision_pages for n in batch) == list(range(1, 19))  # each page once
    assert all(len(b) <= 3 for b in reader.vision_pages)                                    # batched
    assert all(max(s) <= 1568 for s in reader.image_sizes)                                  # resized
    by = {(t.test, t.source_page): t for t in ex.tests}
    assert by[("Hemoglobin", 2)].value == "11.2" and by[("Hemoglobin", 2)].unit == "g/dL"
    assert by[("Hemoglobin", 2)].reference_range == "13.0 - 17.0" and by[("Hemoglobin", 2)].flag == "low"
    assert by[("Hemoglobin", 17)].reference_range == "" and by[("Hemoglobin", 17)].flag == "low"  # not invented
    assert by[("Platelet Count", 2)].value == "1,50,000" and by[("Creatinine", 12)].value == "0.90"  # unaltered
    assert by[("TSH", 9)].flag == "high" and by[("HDL Cholesterol", 7)].flag == "low"
    assert len(ex.tests) == 3 + len(DETAIL) + 1
    assert "[Page 16]" in text and "Uric Acid | 6.1" in text


async def test_18_page_report_end_to_end_upload_background_and_chat(client, fake_llm, ai_on, set_mode):
    set_mode("mock", ANTHROPIC_API_KEY="test-key", REPORT_TEXT_MAX_CHARS="700")
    truth = eighteen_page_truth()
    reader = FakeReader(truth)
    answers = []

    def responder(messages, purpose):
        if purpose == "answer":
            answers.append(messages)
            return {"reply": "TSH shows how your thyroid works; yours is high (see page 9).", "handoff": False,
                    "language": "en", "used_tests": ["TSH"], "needs_doctor": False}
        return reader(messages, purpose)
    fake_llm.responder = responder

    r = await client.post("/reports/ingest", headers=LH, data={"phone": A, "report_id": "RPT-18"},
                          files={"pdf_file": ("r.pdf", eighteen_page_pdf(truth), "application/pdf")})
    j = r.json()
    assert r.status_code == 200 and j["extraction_status"] == "pending" and j["total_pages"] == 18
    assert j["delivery_status"] == "after_processing"  # nothing goes out before the report is ready
    assert not db.col("outbox").count_documents({})

    await pipeline.drain()
    assert {o["kind"] for o in db.col("outbox").find()} == {"template"}  # the PDF goes inside the template
    rep = db.col("reports").find_one({"report_id": "RPT-18"})
    assert rep["extraction"]["status"] == "completed" and rep["extraction"]["processed_pages"] == 18
    assert len(rep["structured"]["tests"]) == 18 and rep["parse_status"] == "ok"

    ans = await answer_message(A, "What does my TSH mean?")
    assert "13.4" in ans.reply and "page" not in ans.reply.lower()  # value card by code; page words removed
    system, user = answers[-1][0]["content"], answers[-1][-1]["content"]
    assert "TSH|13.4|" in user and "Uric Acid" not in user + system  # only the asked test's section, no pages
    assert "<report_pages>" not in user and "CARD SHOWN ABOVE YOUR REPLY for: TSH" in user


async def test_question_while_report_is_still_being_read(fake_llm):
    db.insert("reports", {"report_id": "RPT-P", "phone": A, "raw_text": "", "structured": {"tests": []},
                          "extraction": {"status": "processing", "total_pages": 18}})
    ans = await answer_message(A, "What is my hemoglobin?")
    assert "Give me a moment" in ans.reply and "page" not in ans.reply.lower()
    again = await answer_message(A, "hello??")
    assert again.silent  # the "one moment" note is sent once
    assert db.col("reports").find_one({"report_id": "RPT-P"})["waiting_question"]["text"] == "What is my hemoglobin?"  # kept over small talk
    assert not [c for c in fake_llm.calls if c["purpose"] == "answer"]


# ------------------------------------------------- short native reports ---

def native_pages(n: int) -> list[dict]:
    pages = [{"kind": "text", "lines": ["Synthetic Lab - Patient: Test Person - Date 2026-12-01",
                                        line(row("Hemoglobin", "13.5", "g/dL", "12 - 16")),
                                        line(row("Glucose Fasting", "92", "mg/dL", "70 - 100"))]}]
    for i in range(2, n + 1):
        pages.append({"kind": "text", "lines": [f"Section {i}", line(row(f"Marker {i}", f"{i}.25", "U/L", "1 - 10")),
                                                "Interpretation notes for the doctor. " * 3]})
    return pages


@pytest.mark.parametrize("n", [2, 3])
async def test_short_text_reports_inline_and_unchanged(client, fake_llm, ai_on, n):
    reader = FakeReader()
    fake_llm.responder = reader
    r = await client.post("/reports/ingest", headers=LH, data={"phone": A},
                          files={"pdf_file": ("r.pdf", build_pdf(native_pages(n)), "application/pdf")})
    j = r.json()
    assert j["extraction_status"] == "completed" and j["total_pages"] == n and j["tests_found"] == 2 + (n - 1)
    assert reader.vision_pages == []  # no images sent for text pages
    rep = db.col("reports").find_one({"phone": A})
    assert {t["source_page"] for t in rep["structured"]["tests"]} == set(range(1, n + 1))
    assert next(t for t in rep["structured"]["tests"] if t["test"] == "Marker 2")["value"] == "2.25"


async def test_long_text_report_is_not_truncated(fake_llm, ai_on):
    """The old reader only saw the first 12,000 characters; values on later pages were lost."""
    pages = native_pages(25)
    for p in pages:
        p["lines"] += ["Long explanatory paragraph about this section of the report. " * 2] * 12
    fake_llm.responder = FakeReader()
    ex, text = await read(build_pdf(pages))
    assert len(text) > 30000 and ex.status == "completed"
    assert {t.source_page for t in ex.tests} == set(range(1, 26))
    assert any(t.test == "Marker 25" and t.value == "25.25" for t in ex.tests)


async def test_without_ai_text_tables_use_rule_based_parser(fake_llm):
    table = [["Test", "Result", "Unit", "Reference Range"], ["Hemoglobin", "13.5", "g/dL", "12 - 16"],
             ["Platelets", "250", "10^3/uL", "150 - 410"]]
    ex, _ = await read(build_pdf([{"kind": "text", "lines": ["Synthetic Lab report"] * 6, "table": table}] * 2))
    assert ex.status == "completed" and {t.method for t in ex.tests} == {"rules"}
    assert {(t.test, t.source_page) for t in ex.tests} == {("Hemoglobin", 1), ("Platelets", 1),
                                                           ("Hemoglobin", 2), ("Platelets", 2)}
    assert ex.parse_status == "rule_based" and not fake_llm.calls


# --------------------------------------------------------- picture pages ---

async def test_scanned_pdf(fake_llm, ai_on):
    truth = {1: {"kind": "results", "rows": CBC}, 2: {"kind": "results", "rows": [DETAIL[9][0]]}}
    fake_llm.responder = FakeReader(truth)
    ex, _ = await read(build_pdf([{"kind": "image", "lines": [line(r) for r in truth[n]["rows"]]} for n in (1, 2)]))
    assert ex.status == "completed" and ex.methods["vision"] == 2 and len(ex.tests) == 4


async def test_image_table_and_chart_and_mixed_pages(fake_llm, ai_on):
    """Mixed PDF: native text page, picture table page, vector chart page, picture gauge page, blank page."""
    truth = {2: {"kind": "results", "rows": CBC},
             4: {"kind": "results", "rows": [row("Hemoglobin", "11.2", "g/dL", "", "low")],
                 "text": "Hemoglobin gauge 11.2 g/dL LOW\nHemoglobin | 11.2 | g/dL |  | low"}}
    pages = [{"kind": "text", "lines": ["Synthetic Lab", line(row("TSH", "2.10", "uIU/mL", "0.27 - 4.20"))] * 4},
             {"kind": "image", "lines": [line(r) for r in CBC]},
             {"kind": "chart"},
             {"kind": "image", "lines": ["Hemoglobin gauge 11.2 LOW"]},
             {"kind": "blank"}]
    reader = FakeReader(truth)
    fake_llm.responder = reader
    ex, _ = await read(build_pdf(pages))
    assert sorted(n for b in reader.vision_pages for n in b) == [2, 3, 4]  # only pages without enough text
    methods = {p.page: p.method for p in ex.pages}
    assert methods == {1: "native", 2: "vision", 3: "vision", 4: "vision", 5: "blank"}
    assert ex.status == "completed" and ex.processed_pages == 5
    assert {(t.test, t.source_page) for t in ex.tests} >= {("TSH", 1), ("Hemoglobin", 2), ("Hemoglobin", 4)}


async def test_some_unreadable_pages_keep_the_rest(fake_llm, ai_on):
    truth = eighteen_page_truth()
    truth[5] = {"kind": "unreadable", "rows": []}
    truth[9] = {"kind": "unreadable", "rows": []}
    fake_llm.responder = FakeReader(truth)
    ex, _ = await read(eighteen_page_pdf(truth))
    assert ex.status == "partially_completed" and ex.unreadable_pages == [5, 9] and ex.processed_pages == 16
    assert len(ex.tests) == 18 - 2 and not any(t.source_page in (5, 9) for t in ex.tests)


async def test_partial_report_tells_ai_which_pages_are_missing(fake_llm, ai_on):
    truth = eighteen_page_truth()
    truth[9] = {"kind": "unreadable", "rows": []}
    fake_llm.responder = FakeReader(truth)
    ex, text = await read(eighteen_page_pdf(truth))
    db.insert("reports", {"report_id": "RPT-PART", "phone": A, **pipeline.to_report_fields(ex, text)})
    seen = []

    def answer(messages, purpose):
        seen.append(messages[-1]["content"])
        return {"reply": "I don't see TSH in the results I have; our lab team can check it.", "handoff": False,
                "language": "en", "used_tests": [], "needs_doctor": True}
    fake_llm.responder = answer
    await answer_message(A, "What is my TSH?")
    assert "some results may not be listed yet" in seen[-1] and "page" not in seen[-1].split("NOTE:")[1].split("\n")[0]


async def test_missing_reference_ranges_are_not_invented(fake_llm, ai_on):
    truth = {1: {"kind": "results", "rows": [row("Ferritin", "35.0", "ng/mL", ""), row("CRP", "4.2", "", "")]}}
    fake_llm.responder = FakeReader(truth)
    ex, _ = await read(build_pdf([{"kind": "image", "lines": ["Ferritin 35.0", "CRP 4.2"]}]))
    f = {t.test: t for t in ex.tests}
    assert f["Ferritin"].reference_range == "" and f["Ferritin"].flag == "unknown"
    assert f["CRP"].unit == "" and f["CRP"].value == "4.2"


async def test_value_not_on_its_page_is_dropped_and_unclear_marked_uncertain(fake_llm, ai_on):
    truth = {1: {"kind": "results", "rows": [row("Hemoglobin", "11.2", "g/dL", "13 - 17")],
                 "extra_rows": [row("Hemoglobin", "11.2", "g/dL", "13 - 17"),
                                row("Ghost Test", "999", "mg/dL", ""),                           # not on page
                                {**row("Sodium", "[unclear]", "mmol/L", ""), "unclear": True},   # unreadable value
                                {**row("Potassium", "11.2", "[unclear]", ""), "unclear": True}]}}
    fake_llm.responder = FakeReader(truth)
    ex, _ = await read(build_pdf([{"kind": "image", "lines": ["x"]}]))
    names = {t.test: t for t in ex.tests}
    assert "Ghost Test" not in names and "Sodium" not in names and ex.dropped_values == 2
    assert names["Potassium"].uncertain and names["Potassium"].confidence < 0.5
    assert not names["Hemoglobin"].uncertain


async def test_corrupted_pdf(client, fake_llm, ai_on):
    bad = b"%PDF-1.4\n" + b"\x00garbage" * 200
    ex, text = await read(bad)
    assert ex.status == "failed" and text == "" and "could not be opened" in ex.warnings[0]
    r = await client.post("/reports/ingest", headers=LH, data={"phone": A},
                          files={"pdf_file": ("r.pdf", bad, "application/pdf")})
    assert r.status_code == 422 and "damaged" in r.json()["detail"]
    assert db.col("reports").count_documents({}) == 0  # nothing half-stored, nothing sent


async def test_large_pdf_over_page_limit_is_partial_not_complete(fake_llm, ai_on, set_mode):
    set_mode("mock", ANTHROPIC_API_KEY="test-key", EXTRACT_MAX_PAGES="20")
    fake_llm.responder = FakeReader()
    ex, _ = await read(build_pdf(native_pages(26)))
    assert ex.total_pages == 26 and ex.processed_pages == 20 and ex.skipped_pages == list(range(21, 27))
    assert ex.status == "partially_completed" and "first 20 of 26" in ex.warnings[0]


async def test_repeated_test_names_keep_each_occurrence(fake_llm, ai_on):
    truth = {1: {"kind": "results", "rows": [row("Glucose", "126", "mg/dL", "70 - 100", "high"),
                                             row("Glucose", "126", "mg/dL", "70 - 100", "high")]},   # dup on page
             2: {"kind": "results", "rows": [row("Glucose", "126", "mg/dL", "70 - 100", "high"),     # summary again
                                             row("Glucose (PP)", "182", "mg/dL", "< 140", "high")]}}
    fake_llm.responder = FakeReader(truth)
    ex, _ = await read(build_pdf([{"kind": "image", "lines": ["a"]}, {"kind": "image", "lines": ["b"]}]))
    got = sorted((t.test, t.value, t.source_page) for t in ex.tests)
    assert got == [("Glucose", "126", 1), ("Glucose", "126", 2), ("Glucose (PP)", "182", 2)]


# ----------------------------------------------------- failure handling ---

async def test_vision_retry_then_success(fake_llm, ai_on):
    reader = FakeReader({1: {"kind": "results", "rows": CBC}}, fail_first=1)
    fake_llm.responder = reader
    ex, _ = await read(build_pdf([{"kind": "image", "lines": ["x"]}]))
    assert ex.status == "completed" and len(ex.tests) == 3


async def test_vision_down_is_an_honest_failure(fake_llm, ai_on, set_mode, caplog):
    set_mode("mock", REPORT_OCR="off")
    fake_llm.responder = FakeReader(fail_always=True)
    ex, _ = await read(build_pdf([{"kind": "image", "lines": ["x"]}] * 4))
    assert ex.status == "failed" and ex.failed_pages == [1, 2, 3, 4] and ex.tests == []


async def test_no_ocr_picture_pages_fail_honestly(fake_llm, set_mode):
    set_mode("mock", REPORT_OCR="off")
    ex, _ = await read(build_pdf([{"kind": "image", "lines": ["x"]}] * 2))
    assert ex.status == "failed" and ex.unreadable_pages == [1, 2] and not fake_llm.calls
    assert any("OCR" in w for w in ex.warnings)


async def test_ocr_fallback_marks_values_uncertain(fake_llm, ai_on, monkeypatch):
    fake_llm.responder = FakeReader(fail_always=True)
    monkeypatch.setattr(pipeline, "ocr_available", lambda: True)
    monkeypatch.setattr(pipeline, "ocr_image", lambda jpeg: "Synthetic Lab - Complete Blood Count - sample report\n"
                        + line(CBC[0]) + "\nInterpretation: see doctor")
    fake_llm.responder = lambda m, p: (LLMError("API error 529") if p == "page_vision"
                                       else FakeReader()(m, p))
    ex, _ = await read(build_pdf([{"kind": "image", "lines": ["x"]}]))
    assert ex.pages[0].method == "ocr" and ex.tests[0].value == "11.2" and ex.tests[0].uncertain


async def test_failed_report_gives_honest_message_in_chat(fake_llm):
    db.insert("reports", {"report_id": "RPT-F", "phone": A, "raw_text": "", "structured": {"tests": []},
                          "extraction": {"status": "failed", "total_pages": 18}})
    ans = await answer_message(A, "What does my report show?")
    assert "team is reviewing your report" in ans.reply and "read" not in ans.reply.lower().replace("ready", "")
    assert not [c for c in fake_llm.calls if c["purpose"] == "answer"]


# ------------------------------------------------- isolation, cache, ops ---

async def test_each_patient_gets_only_their_own_report(client, fake_llm, ai_on):
    t_a = {1: {"kind": "results", "rows": [row("TSH", "13.4", "uIU/mL", "0.27 - 4.20", "high")]}}
    t_b = {1: {"kind": "results", "rows": [row("TSH", "1.95", "uIU/mL", "0.27 - 4.20")]}}
    pdf = build_pdf([{"kind": "image", "lines": ["x"]}])
    for phone, truth in ((A, t_a), (B, t_b)):
        fake_llm.responder = FakeReader(truth)
        ex, text = await read(pdf)
        db.insert("reports", {"report_id": f"R-{phone}", "phone": phone, **pipeline.to_report_fields(ex, text)})
    seen = []
    fake_llm.responder = lambda m, p: seen.append(m) or {"reply": "Your TSH is in the report.", "handoff": False,
                                                         "language": "en", "used_tests": [], "needs_doctor": False}
    await answer_message(B, "What does my TSH mean?")
    prompt = json.dumps(seen[-1])
    assert "1.95" in prompt and "13.4" not in prompt


async def test_same_pdf_uploaded_again_reuses_result(client, fake_llm, ai_on):
    truth = {1: {"kind": "results", "rows": CBC}}
    reader = FakeReader(truth)
    fake_llm.responder = reader
    pdf = build_pdf([{"kind": "image", "lines": ["x"]}] * 1)
    await client.post("/reports/ingest", headers=LH, data={"phone": A, "report_id": "R1"},
                      files={"pdf_file": ("r.pdf", pdf, "application/pdf")})
    await pipeline.drain()
    calls = len(reader.vision_pages)
    r = await client.post("/reports/ingest", headers=LH, data={"phone": A, "report_id": "R2"},
                          files={"pdf_file": ("r.pdf", pdf, "application/pdf")})
    assert r.json()["extraction_status"] == "completed" and r.json()["tests_found"] == 3
    assert len(reader.vision_pages) == calls  # no second AI read
    assert db.col("reports").find_one({"report_id": "R2"})["extraction"]["reused_from"] == "R1"


async def test_restart_resumes_unfinished_and_admin_reprocess(client, fake_llm, ai_on):
    truth = {1: {"kind": "results", "rows": CBC}}
    fake_llm.responder = FakeReader(truth)
    from bson.binary import Binary
    db.insert("reports", {"report_id": "R-STUCK", "phone": A, "raw_text": "", "structured": {"tests": []},
                          "pdf": Binary(build_pdf([{"kind": "image", "lines": ["x"]}])),
                          "extraction": {"status": "processing", "total_pages": 1}})
    assert pipeline.resume_unfinished() == 1
    await pipeline.drain()
    assert db.col("reports").find_one({"report_id": "R-STUCK"})["extraction"]["status"] == "completed"

    r = await client.post("/admin/reports/R-STUCK/reprocess", headers=AH)
    assert r.status_code == 200
    await pipeline.drain()
    info = (await client.get("/admin/reports/R-STUCK/extraction", headers=AH)).json()
    assert info["extraction"]["status"] == "completed" and info["tests_found"] == 3
    assert (await client.post("/admin/reports/R-STUCK/reprocess", headers=LH)).status_code == 401


async def test_logs_have_no_patient_data(fake_llm, ai_on, caplog):
    truth = {1: {"kind": "results", "rows": [row("Hemoglobin", "11.2", "g/dL", "13 - 17", "low")]}}
    fake_llm.responder = FakeReader(truth)
    with caplog.at_level(logging.INFO, logger="labbot.pipeline"):
        await pipeline.extract_report(build_pdf([{"kind": "image", "lines": ["x"]}]), phone=A, report_id="RPT-LOG")
    logs = caplog.text
    assert "extraction report=RPT-LOG status=completed pages=1 processed=1" in logs
    assert A not in logs and "11.2" not in logs and "Hemoglobin" not in logs


def test_render_pages_size_and_format():
    pdf = build_pdf([{"kind": "image", "lines": ["x"]}])
    img = pipeline.render_pages(pdf, [1], 1568)[1]
    im = Image.open(io.BytesIO(img))
    assert im.format == "JPEG" and max(im.size) == 1568 and len(img) < 600_000
