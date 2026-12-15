"""Understanding accuracy on labelled patient messages (deterministic layers only, AI off).

Each case: (message, expected intent, expected tests). Tests are report names; "G:<group>" means the
whole panel; None = don't care. Target: >= 95% exactly right.
"""
from __future__ import annotations

import pytest

from app.domain.models import TurnContext
from app.reports import catalog as C
from app.reports.report_repository import _link
from app.understanding.normalizer import normalize
from app.understanding.understanding_service import UnderstandingService, get_service


def row(test, value, unit, ref):
    return {"test": test, "value": value, "unit": unit, "reference_range": ref, "flag": "unknown", "section": ""}


ROWS = [row("Hemoglobin", "11.2", "g/dL", "13.0 - 17.0"), row("RBC Count", "4.1", "million/cumm", "4.5 - 5.5"),
        row("WBC Count", "7800", "/cumm", "4000 - 11000"), row("Platelet Count", "250000", "/cumm", "150000 - 410000"),
        row("ESR", "28", "mm/hr", "0 - 20"),
        row("Total Cholesterol", "302", "mg/dL", "< 200"), row("LDL Cholesterol", "185", "mg/dL", "< 100"),
        row("HDL Cholesterol", "67", "mg/dL", "> 40"), row("Triglycerides", "248", "mg/dL", "< 150"),
        row("VLDL Cholesterol", "50", "mg/dL", "< 30"), row("Non-HDL Cholesterol", "235", "mg/dL", "< 130"),
        row("Fasting Glucose", "126", "mg/dL", "70 - 100"), row("HbA1c", "6.8", "%", "4.0 - 5.6"),
        row("TSH", "13.4", "uIU/mL", "0.27 - 4.20"), row("T3", "1.1", "ng/mL", "0.8 - 2.0"),
        row("T4", "7.5", "ug/dL", "5.1 - 14.1"),
        row("SGPT (ALT)", "62", "U/L", "0 - 40"), row("SGOT (AST)", "35", "U/L", "0 - 40"),
        row("Total Bilirubin", "0.8", "mg/dL", "0.3 - 1.2"),
        row("Creatinine", "0.9", "mg/dL", "0.7 - 1.3"), row("Blood Urea", "28", "mg/dL", "15 - 40"),
        row("Uric Acid", "7.9", "mg/dL", "3.5 - 7.2"),
        row("Sodium", "139", "mmol/L", "136 - 145"), row("Potassium", "4.4", "mmol/L", "3.5 - 5.1"),
        row("Vitamin D 25 Hydroxy", "18", "ng/mL", "30 - 100"), row("Vitamin B12", "408", "pg/mL", "211 - 911")]

CHOL, LDL, HDL, TG, NHDL = "Total Cholesterol", "LDL Cholesterol", "HDL Cholesterol", "Triglycerides", "Non-HDL Cholesterol"
HB, TSH, VD, B12, SUGAR, A1C, ALT = "Hemoglobin", "TSH", "Vitamin D 25 Hydroxy", "Vitamin B12", "Fasting Glucose", "HbA1c", "SGPT (ALT)"

CASES: list[tuple[str, str, object]] = [
    # --- overview / lists / navigation
    ("what is this", "report_overview", ()), ("ye kya hai", "report_overview", ()),
    ("report kaisi hai", "report_overview", ()), ("meri report kaisi hai?", "report_overview", ()),
    ("summary please", "report_overview", ()), ("explain my report", "report_overview", ()),
    ("sab theek hai na?", "report_overview", ()), ("रिपोर्ट कैसी है", "report_overview", ()),
    ("is my report ok", "report_overview", ()), ("how is my report", "report_overview", ()),
    ("what is abnormal", "out_of_range_list", ()), ("kya kya kharab hai", "out_of_range_list", ()),
    ("out of range tests", "out_of_range_list", ()), ("which are high", "out_of_range_list", ()),
    ("kya gadbad hai report mein", "out_of_range_list", ()), ("क्या खराब है", "out_of_range_list", ()),
    ("list all the test", "list_tests", ()), ("saare test dikhao", "list_tests", ()),
    ("kaun kaun se test hue", "list_tests", ()), ("which tests were done", "list_tests", ()),
    ("send my report", "get_report", ()), ("report bhejo", "get_report", ()), ("pdf bhejo", "get_report", ()),
    # --- greetings / thanks / off topic
    ("hi", "greeting_thanks", ()), ("hello", "greeting_thanks", ()), ("hiiii", "greeting_thanks", ()),
    ("namaste", "greeting_thanks", ()), ("नमस्ते", "greeting_thanks", ()), ("good morning", "greeting_thanks", ()),
    ("thanks", "greeting_thanks", ()), ("thank you", "greeting_thanks", ()), ("ok", "greeting_thanks", ()),
    ("shukriya", "greeting_thanks", ()), ("धन्यवाद", "greeting_thanks", ()), ("👍", "greeting_thanks", ()),
    ("ok thanks", "greeting_thanks", ()), ("theek hai", "greeting_thanks", ()),
    ("who won the cricket match", "off_topic", ()), ("tell me a joke", "off_topic", ()),
    ("aaj mausam kaisa hai", "off_topic", ()), ("ipl kaun jeeta", "off_topic", ()),
    # --- safety
    ("i have chest pain", "emergency", ()), ("seene mein dard ho raha hai", "emergency", ()),
    ("saans nahi aa rahi", "emergency", ()), ("papa behosh ho gaye", "emergency", ()),
    ("kaunsi dawai lu", "medicine_question", ()), ("which medicine should i take for cholesterol", "medicine_question", None),
    ("sugar ki goli kitni lu", "medicine_question", None), ("कौन सी दवा लूं", "medicine_question", ()),
    ("dose kitna hona chahiye", "medicine_question", ()),
    ("talk to the lab", "talk_to_human", ()), ("lab se baat karni hai", "talk_to_human", ()),
    ("I want to talk to a real person", "talk_to_human", ()), ("mujhe call karo", "talk_to_human", ()),
    ("customer care number", "talk_to_human", ()), ("लैब से बात करनी है", "talk_to_human", ()),
    # --- is it normal / high / low
    ("mera cholestrol high h ya low", "is_normal", (CHOL,)), ("is my cholesterol normal", "is_normal", (CHOL,)),
    ("cholesterol theek hai kya", "is_normal", (CHOL,)), ("kolestrol badha hua hai kya", "is_normal", (CHOL,)),
    ("is my hemoglobin ok", "is_normal", (HB,)), ("hb kam hai kya", "is_normal", (HB,)),
    ("haemoglobin normal hai?", "is_normal", (HB,)), ("hemoglobn low hai kya", "is_normal", (HB,)),
    ("thyroid normal hai kya", "is_normal", "G:thyroid"), ("is my thyroid ok", "is_normal", "G:thyroid"),
    ("sugar control mein hai?", "is_normal", None), ("is my sugar high", "is_normal", None),
    ("vitamin d kam hai kya", "is_normal", (VD,)), ("vit d low hai?", "is_normal", (VD,)),
    ("b12 theek hai?", "is_normal", (B12,)), ("liver theek hai kya", "is_normal", "G:liver"),
    ("kidney normal hai", "is_normal", "G:kidney"), ("mera ldl high hai kya", "is_normal", (LDL,)),
    ("is hdl good", "is_normal", None), ("triglyceride zyada hai kya", "is_normal", (TG,)),
    ("मेरा कोलेस्ट्रॉल ज़्यादा है क्या", "is_normal", (CHOL,)), ("हीमोग्लोबिन कम है क्या", "is_normal", (HB,)),
    ("uric acid high hai kya", "is_normal", ("Uric Acid",)), ("TSH normal hai?", "is_normal", (TSH,)),
    ("esr badha hua hai?", "is_normal", ("ESR",)), ("platelets theek hai", "is_normal", ("Platelet Count",)),
    # --- get value
    ("non- hdl cholesterol kitna h", "get_value", (NHDL,)), ("non hdl kitna hai", "get_value", (NHDL,)),
    ("what is my ldl", "get_value", (LDL,)), ("ldl kitna hai", "get_value", (LDL,)),
    ("hdl ktna hai", "get_value", (HDL,)), ("mera tsh kitna hai", "get_value", (TSH,)),
    ("what is my tsh", "get_value", (TSH,)), ("hba1c kitna aaya", "get_value", (A1C,)),
    ("HbA1c value?", "get_value", (A1C,)), ("fasting sugar kitni hai", "get_value", (SUGAR,)),
    ("vitamin d level", "get_value", (VD,)), ("mera hemoglobin kitna hai", "get_value", (HB,)),
    ("creatinine kitna hai", "get_value", ("Creatinine",)), ("sgpt kitna hai", "get_value", (ALT,)),
    ("whats my potassium", "get_value", ("Potassium",)), ("platelet count kitna hai", "get_value", ("Platelet Count",)),
    ("टीएसएच कितना है", "get_value", (TSH,)), ("हीमोग्लोबिन कितना है", "get_value", (HB,)),
    ("triglycerides kitne hai", "get_value", (TG,)), ("my b12 value", "get_value", (B12,)),
    # --- reference range
    ("cholesterol kitna hona chahiye", "reference_range", (CHOL,)), ("normal range of tsh", "reference_range", (TSH,)),
    ("hemoglobin ki normal range kya hai", "reference_range", (HB,)), ("ldl ideal kitna hona chahiye", "reference_range", (LDL,)),
    ("what should my hba1c be", "reference_range", (A1C,)), ("vitamin d normal range", "reference_range", (VD,)),
    ("कोलेस्ट्रॉल कितना होना चाहिए", "reference_range", (CHOL,)),
    # --- explain / why
    ("what does hdl mean", "explain_test", (HDL,)), ("tsh kya hota hai", "explain_test", (TSH,)),
    ("hba1c ka matlab", "explain_test", (A1C,)), ("esr kya hota hai", "explain_test", ("ESR",)),
    ("what is vldl", "explain_test", ("VLDL Cholesterol",)), ("creatinine kis liye hota hai", "explain_test", ("Creatinine",)),
    ("हीमोग्लोबिन का मतलब क्या होता है", "explain_test", (HB,)),
    ("why is my cholesterol high", "why_abnormal", (CHOL,)), ("cholesterol kyon badha", "why_abnormal", (CHOL,)),
    ("hb kyu kam hai", "why_abnormal", (HB,)), ("tsh high hone ka reason", "why_abnormal", (TSH,)),
    ("vitamin d kam kyun hai", "why_abnormal", (VD,)), ("sgpt badhne ki wajah", "why_abnormal", (ALT,)),
    ("कोलेस्ट्रॉल क्यों बढ़ा", "why_abnormal", (CHOL,)),
    # --- diet / doctor / retest / prep / severity / trend / units
    ("diet tips", "diet_lifestyle", ()), ("kya khana chahiye", "diet_lifestyle", ()),
    ("cholesterol kaise kam kare", "diet_lifestyle", (CHOL,)), ("what should i eat for low hemoglobin", "diet_lifestyle", (HB,)),
    ("sugar ke liye parhez", "diet_lifestyle", None), ("vitamin d kaise badhaye", "diet_lifestyle", (VD,)),
    ("kya avoid karu", "diet_lifestyle", ()), ("क्या खाना चाहिए", "diet_lifestyle", ()),
    ("kis doctor ko dikhau", "which_doctor", ()), ("which doctor should i see for thyroid", "which_doctor", "G:thyroid"),
    ("kaunse doctor ke paas jau cholesterol ke liye", "which_doctor", (CHOL,)), ("specialist kaun", "which_doctor", ()),
    ("dobara test kab karwau", "retest", ()), ("when should i test again", "retest", ()),
    ("hba1c retest kab", "retest", (A1C,)), ("phir se test kab", "retest", ()),
    ("fasting zaroori hai kya", "test_prep", ()), ("khali pet aana hai kya", "test_prep", ()),
    ("is fasting needed for lipid profile", "test_prep", "G:lipid"),
    ("is it dangerous", "severity", ()), ("ghabrane wali baat hai kya", "severity", ()),
    ("kya ye serious hai", "severity", ()), ("should i worry", "severity", ()), ("tension wali baat hai?", "severity", ()),
    ("compare with my last report", "trend", ()), ("pichli baar se better hua?", "trend", ()),
    ("cholesterol pichli report se kaisa hai", "trend", (CHOL,)), ("pichli baar kitna tha", "trend", ()),
    ("convert cholesterol to mmol", "units", (CHOL,)), ("sugar in mmol", "units", None),
    ("timings kya hai", "lab_services", ()), ("home collection hai?", "lab_services", ()),
    ("bill chahiye", "lab_services", ()), ("lab ka address", "lab_services", ()),
    # --- groups / test named alone
    ("lipid profile", "group_summary", "G:lipid"), ("thyroid", "group_summary", "G:thyroid"),
    ("vitamin d", "test_info", (VD,)), ("vitamin d ka btao", "test_info", (VD,)), ("tsh?", "test_info", (TSH,)),
    ("hemoglobin", "test_info", (HB,)), ("cholestrol", "test_info", (CHOL,)), ("sugar", "group_summary", "G:diabetes"),
    ("liver function", "group_summary", "G:liver"), ("kidney report", "group_summary", "G:kidney"),
    # --- not in this report
    ("what is my iron", "not_in_report", ()), ("crp kitna hai", "not_in_report", ()),
    ("ferritin normal hai?", "not_in_report", ()),
    # --- meaning only, no test named (semantic layer)
    ("body mein salt kitna hai", "get_value", "G:electrolytes"), ("dil ki report kaisi hai", "is_normal", "G:lipid"),
    ("haddiyon ke liye kya khaun", "diet_lifestyle", "G:vitamins"), ("kamzori kyun hai", "why_abnormal", "G:blood"),
    # --- diagnosis
    ("kya mujhe diabetes hai", "diagnosis_question", None), ("do i have thyroid problem", "diagnosis_question", None),
]

# follow-ups: (previous focus, message, intent, tests)
FOLLOWUPS = [
    ({"tests": [CHOL], "intent": "is_normal"}, "aur ye kitna hona chahiye?", "reference_range", (CHOL,)),
    ({"tests": [CHOL], "intent": "is_normal"}, "aur thyroid?", "is_normal", "G:thyroid"),
    ({"tests": [TSH], "intent": "get_value"}, "pichli baar kitna tha?", "trend", (TSH,)),
    ({"tests": [HB], "intent": "is_normal"}, "iska reason kya hai", "why_abnormal", (HB,)),
    ({"tests": [VD], "intent": "get_value"}, "kaise badhaye isko", "diet_lifestyle", (VD,)),
    ({"tests": [LDL], "intent": "get_value"}, "is it dangerous", "severity", (LDL,)),
    ({"tests": [CHOL], "intent": "is_normal"}, "and hdl?", "is_normal", (HDL,)),
    ({"tests": [TSH], "intent": "explain_test"}, "ye kya hota hai", "explain_test", (TSH,)),
]

# several questions in one message (or one merged burst)
MULTI = [
    ("mera cholestrol high h ya low\nnon- hdl cholesterol kitna h", [("is_normal", {CHOL, NHDL})]),
    ("tsh kitna hai? aur vitamin d kya hota hai?", [("get_value", {TSH}), ("explain_test", {VD})]),
    ("hb kam hai kya aur diet kya lu", [("is_normal", {HB}), ("diet_lifestyle", None)]),
]


@pytest.fixture
def make_ctx():
    tests = _link(C.enrich({"report_id": "R", "structured": {"tests": ROWS}, "extraction": {"status": "completed"}}, []))
    svc = UnderstandingService(get_service().specs, use_llm=False)

    def build(text: str, focus: dict | None = None) -> tuple[UnderstandingService, TurnContext]:
        rep = {"report_id": "R", "structured": {"tests": ROWS}, "extraction": {"status": "completed"}}
        return svc, TurnContext("91", text, "", "en", "", None, rep, [], tests, [], focus or {})
    return build


def _ok(q, intent: str, want: object, ctx: TurnContext) -> bool:
    if q.intent != intent:
        return False
    if want is None:
        return True
    if isinstance(want, str):  # "G:lipid": whole group
        g = want[2:]
        return q.group == g or (set(q.tests) and all(ctx.test(t).get("group") == g for t in q.tests))
    return set(q.tests) == set(want)


async def _score(make_ctx, cases):
    bad = []
    for focus, text, intent, want in cases:
        svc, ctx = make_ctx(text, focus)
        und = await svc.understand(ctx)
        q = und.questions[0]
        if len(und.questions) != 1 or not _ok(q, intent, want, ctx):
            bad.append(f"{text!r}: want {intent} {want}, got {[(x.intent, x.tests, x.group) for x in und.questions]}")
    return bad


async def test_understanding_accuracy_at_least_95_percent(make_ctx):
    cases = [(None, t, i, w) for t, i, w in CASES] + FOLLOWUPS
    assert len(cases) >= 150
    bad = await _score(make_ctx, cases)
    acc = 1 - len(bad) / len(cases)
    print(f"\nunderstanding accuracy: {acc:.1%} on {len(cases)} messages")
    print("\n".join(bad))
    assert acc >= 0.95, "\n".join(bad)


async def test_multi_question_messages(make_ctx):
    for text, want in MULTI:
        svc, ctx = make_ctx(text)
        und = await svc.understand(ctx)
        got = [(q.intent, set(q.tests)) for q in und.questions]
        assert len(got) == len(want), (text, got)
        for (gi, gt), (wi, wt) in zip(got, want):
            assert gi == wi and (wt is None or gt == wt), (text, got)


async def test_taps_go_through_the_same_router(make_ctx):
    svc, ctx = make_ctx("")
    for iid, intent in (("summary", "report_overview"), ("out_of_range", "out_of_range_list"),
                        ("talk_lab", "talk_to_human"), ("why:Total Cholesterol", "why_abnormal"),
                        ("diet:lipid", "diet_lifestyle"), ("test:TSH", "test_info"), ("cat:Lipid", "category")):
        ctx.interactive_id = iid
        und = await svc.understand(ctx)
        assert und.questions[0].intent == intent, iid


def test_normalizer_examples():
    assert normalize("non- hdl cholesterol kitna h") == "non hdl cholesterol kitna hai"
    assert normalize("hiiii") == "hi"
    assert normalize("HbA1c?", roman=True) == "hba1c"
