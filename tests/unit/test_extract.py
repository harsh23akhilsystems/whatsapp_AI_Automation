import pytest

from app.config import reload_settings
from app.reports.extract import compute_flag, extract_pdf, normalise, rule_based_parse, validate_tests
from tests.conftest import FIXTURES


@pytest.mark.parametrize("fixture,expected_min", [
    ("cbc_report.pdf", 10), ("lipid_report.pdf", 6), ("thyroid_report.pdf", 3),
    ("diabetes_report.pdf", 4), ("full_checkup_new.pdf", 11),
])
def test_rule_based_parse_sample_pdfs(fixture, expected_min):
    text, tables = extract_pdf(FIXTURES / fixture)
    assert "Report ID" in text
    tests = rule_based_parse(tables)
    assert len(tests) >= expected_min
    for t in tests:
        assert t["value"] in text  # values copied verbatim


def test_flags_from_sample():
    _, tables = extract_pdf(FIXTURES / "cbc_report.pdf")
    by = {t["test"]: t for t in rule_based_parse(tables)}
    assert by["Hemoglobin"]["value"] == "11.2" and by["Hemoglobin"]["flag"] == "low"
    assert by["Total WBC Count"]["flag"] == "normal"
    _, tables = extract_pdf(FIXTURES / "lipid_report.pdf")
    by = {t["test"]: t for t in rule_based_parse(tables)}
    assert by["LDL Cholesterol"]["flag"] == "high"
    assert by["HDL Cholesterol"]["flag"] == "low"


@pytest.mark.parametrize("value,ref,flag", [
    ("11.2", "13.0 - 17.0", "low"), ("14", "13.0 - 17.0", "normal"), ("18", "13 - 17", "high"),
    ("242", "< 200", "high"), ("199", "< 200", "normal"), ("38", "> 40", "low"), ("45", "> 40", "normal"),
    ("6.85", "0.27 - 4.20", "high"), ("abc", "1-2", None), ("5", "Negative", None),
])
def test_compute_flag(value, ref, flag):
    assert compute_flag(value, ref) == flag


def test_validate_drops_hallucinated_values():
    text = "Hemoglobin 11.2 g/dL 13.0 - 17.0"
    tests, dropped = validate_tests([
        {"test": "Hemoglobin", "value": "11.2", "unit": "g/dL", "reference_range": "13.0 - 17.0", "flag": "normal"},
        {"test": "Vitamin D", "value": "22.5", "unit": "ng/mL", "reference_range": "30 - 100", "flag": "low"},
    ], text)
    assert dropped == 1 and len(tests) == 1
    assert tests[0]["flag"] == "low"  # recomputed in code, LLM's wrong flag ignored


async def test_normalise_without_key_uses_rule_based():
    text, tables = extract_pdf(FIXTURES / "thyroid_report.pdf")
    structured, status = await normalise(text, tables)
    assert status == "rule_based"
    assert any(t["test"].startswith("TSH") and t["flag"] == "high" for t in structured["tests"])


async def test_normalise_with_llm_validates(fake_llm, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    reload_settings()
    text, tables = extract_pdf(FIXTURES / "thyroid_report.pdf")
    fake_llm.responder = lambda m, p: {"tests": [
        {"test": "TSH (Ultrasensitive)", "value": "6.85", "unit": "uIU/mL", "reference_range": "0.27 - 4.20", "flag": "high"},
        {"test": "Free T4", "value": "1.77", "unit": "ng/dL", "reference_range": "0.9 - 1.7", "flag": "high"},
    ], "summary": "TSH is high."}
    structured, status = await normalise(text, tables)
    assert status == "partial"  # invented Free T4 was dropped
    assert [t["test"] for t in structured["tests"]] == ["TSH (Ultrasensitive)"]


async def test_normalise_llm_failure_falls_back(fake_llm, monkeypatch):
    from app.ai.llm import LLMError

    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    reload_settings()
    fake_llm.responder = lambda m, p: LLMError("boom")
    text, tables = extract_pdf(FIXTURES / "lipid_report.pdf")
    structured, status = await normalise(text, tables)
    assert status == "rule_based" and len(structured["tests"]) == 6
