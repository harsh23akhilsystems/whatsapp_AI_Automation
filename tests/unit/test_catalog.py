"""Deterministic flags, severity, categories, aliases, trends and critical limits (no LLM)."""
from app.reports import catalog as C


def t(test, value, unit="", ref="", flag="unknown"):
    return {"test": test, "value": value, "unit": unit, "reference_range": ref, "flag": flag}


def test_status_and_severity_from_range_not_from_llm_flag():
    a = C.assess(t("Vitamin D 25 Hydroxy", "50.70", "nmol/L", "75 - 250", flag="normal"))  # wrong printed flag
    assert a["status"] == "low" and a["severity"] == "mild" and a["marker"] == "🟡"   # 32% below (band 35%)
    b = C.assess(t("Vitamin D 25 Hydroxy", "30", "nmol/L", "75 - 250"))
    assert b["severity"] == "moderate" and b["marker"] == "🔴"
    assert C.assess(t("Hemoglobin", "12.5", "g/dL", "13.0 - 17.0"))["marker"] == "🟡"   # 4% below: slight
    assert C.assess(t("Cholesterol Total", "212", "mg/dL", "< 200"))["severity"] == "mild"
    assert C.assess(t("HDL", "38", "mg/dL", "> 40"))["status"] == "low"
    assert C.assess(t("TSH", "2.1", "uIU/mL", "0.27 - 4.20"))["marker"] == "🟢"
    no_range = C.assess(t("CRP", "4.2", "mg/L", "", flag="high"))
    assert no_range["status"] == "high" and no_range["severity"] == "mild"            # printed flag fallback
    assert C.assess(t("Remarks", "Reactive", "", ""))["marker"] == "⚪"


def test_critical_values_only_in_matching_units():
    assert C.assess(t("Potassium", "6.9", "mmol/L", "3.5 - 5.1"))["severity"] == "critical"
    assert C.assess(t("Hemoglobin", "6.1", "g/dL", "13 - 17"))["severity"] == "critical"
    assert C.assess(t("Platelet Count", "35000", "/cumm", "150000 - 410000"))["severity"] == "critical"
    assert C.assess(t("Platelet Count", "35", "10^3/uL", "150 - 410"))["severity"] == "critical"
    assert C.assess(t("Glucose Fasting", "450", "mmol/L", "3.9 - 5.5"))["severity"] != "critical"  # other unit


def test_categories_and_aliases():
    tests = [C.assess(x) for x in (t("HbA1c", "6.8", "%", "4 - 5.6"), t("Glucose Fasting", "126", "mg/dL", "70 - 100"),
                                   t("TSH", "13.4", "uIU/mL", "0.27 - 4.2"), t("Vitamin B12", "408", "pg/mL", "211 - 911"),
                                   t("Vitamin D 25 Hydroxy", "50.7", "nmol/L", "75 - 250"),
                                   t("LDL Cholesterol", "184", "mg/dL", "< 100"), t("Hemoglobin", "11.2", "g/dL", "13 - 17"))]
    assert {x["test"] for x in C.resolve_tests("Is my sugar normal?", tests)} == {"HbA1c", "Glucose Fasting"}
    assert [x["test"] for x in C.resolve_tests("vitamin d ka btao", tests)] == ["Vitamin D 25 Hydroxy"]
    assert [x["test"] for x in C.resolve_tests("मेरा थायराइड", tests)] == ["TSH"]
    assert [x["test"] for x in C.resolve_tests("B12?", tests)] == ["Vitamin B12"]
    assert [x["test"] for x in C.resolve_tests("khoon ki kami hai kya", tests)] == ["Hemoglobin"]
    assert C.resolve_tests("what is this", tests) == []
    assert list(C.by_category(tests)) == ["Diabetes", "Lipid", "Thyroid", "Vitamins", "Blood count"]


def test_enrich_dedupes_and_adds_previous_trend():
    rep = {"structured": {"tests": [t("Vitamin D 25 Hydroxy", "50.70", "nmol/L", "75 - 250"),
                                    t("Vitamin D 25 - Hydroxy Serum", "50.70", "nmol/L", "75 - 250"),  # same, other page
                                    t("Glucose Fasting", "126", "mg/dL", "70 - 100")]}}
    old = [{"report_date": "2026-06-10", "structured": {"tests": [t("Vitamin D 25 Hydroxy", "18.2", "nmol/L", "75 - 250")]}}]
    out = C.enrich(rep, old)
    assert len(out) == 2
    assert out[0]["previous"] == {"value": "18.2", "unit": "nmol/L", "date": "2026-06-10", "trend": "up"}
    assert "previous" not in out[1]
    c = C.counts(out)
    assert c == {"total": 2, "normal": 0, "mild": 2, "attention": 0, "unknown": 0, "critical": 0}
