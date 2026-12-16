"""Questions over three reports of one patient (Asha), with a similar second patient (Usha) in the same database.

Each question: the text, what the answer must contain, and for "what was written" questions the comment that must be found.
Run: pytest -q tests/evals/test_multi_report.py   (free: local Postgres and local embedding model, fake AI)"""
from __future__ import annotations

import copy
from dataclasses import dataclass

from tests.rag_data import ASHA_REPORTS

D1, D2, D3 = "10 Jan 2025", "14 Mar 2026", "12 Dec 2026"

# More comments than a usual report has, so that finding the right one is a real test.
_MORE = {
    "A-2025-01": [
        ("Comment (Vitamin B12)", "Vitamin B12 is at the lower end of the range. Vegetarians often have low stores; include milk and curd in the diet."),
        ("Comment (Thyroid)", "Thyroid function is within normal limits. Routine screening once a year is sufficient."),
        ("Comment (Lipid)", "Lipid values are in the desirable range. Continue the present eating habits and daily walking."),
        ("Comment (Kidney)", "Kidney function is preserved. Drink enough water in the summer months."),
        ("Sample note", "The blood sample was slightly haemolysed, so potassium was not reported."),
        ("Doctor's note", "Patient complains of hair fall and weakness. Iron tablets were discussed earlier by the family physician.")],
    "A-2026-03": [
        ("Comment (Thyroid)", "TSH is close to the upper limit. Antibody testing may be considered if symptoms such as weight gain are present."),
        ("Comment (Vitamin D)", "Vitamin D has improved but remains insufficient. Continue sunlight exposure."),
        ("Comment (Blood Count)", "Haemoglobin has recovered to the normal range. Red cell size is normal."),
        ("Comment (Kidney)", "Creatinine is stable. Yearly kidney monitoring is advised because of raised sugar."),
        ("Doctor's note", "Patient is planning travel and wants the next visit in June. Eye check-up for diabetes is due.")],
    "A-2026-12": [
        ("Comment (Diabetes)", "Glycaemic control has worsened since the previous report. An urine albumin test is suggested to check early kidney involvement."),
        ("Comment (Vitamin D)", "Vitamin D is now sufficient. A repeat is not needed for one year."),
        ("Comment (Blood Count)", "Red cells, white cells and platelets are unremarkable on the smear."),
        ("Sample note", "Patient was fasting for nine hours only at the time of collection.")]}

REPORTS = copy.deepcopy(ASHA_REPORTS)
for _rid, _notes in _MORE.items():
    REPORTS[_rid]["notes"] = [*REPORTS[_rid]["notes"], *_notes]


@dataclass
class Q:
    text: str
    has: tuple[str, ...] = ()
    found: str = ""       # part of the comment the search must return (recall@5)
    group: str = "value"


def _v(has, *texts):  # noqa: ANN001, ANN202
    return [Q(t, tuple(has)) for t in texts]


def _n(found, day, *texts):  # noqa: ANN001, ANN202
    return [Q(t, (day,), found, "notes") for t in texts]


def _g(group, has, *texts):  # noqa: ANN001, ANN202
    return [Q(t, tuple(has), group=group) for t in texts]


QUESTIONS: list[Q] = [
    # --- latest report
    *_g("latest", ("8.1", "6.85", D3), "tell me about my last result", "latest report batao", "meri last report kaisi hai", "explain my latest report",
        "aakhri report mein kya tha", "मेरी आखिरी रिपोर्ट बताओ", "my most recent report summary", "nayi report kaisi hai"),
    *_v(("8.1", D3), "hba1c kitna hai", "what is my hba1c", "last report mein hba1c", "मेरा hba1c कितना है", "latest hba1c value"),
    *_v(("156", D3), "fasting sugar kitni hai", "what is my fasting sugar", "last report mein fasting sugar kitni thi"),
    *_v(("6.85", D3), "tsh kitna hai", "what is my tsh", "latest report mein tsh kitna hai", "thyroid kitna hai"),
    *_v(("34.2", D3), "vitamin d kitna hai", "what is my vitamin d level", "latest vitamin d"),
    *_v(("531", D3), "triglycerides kitna hai", "what are my triglycerides", "tg kitna hai"),
    *_v(("0.91", D3), "creatinine kitna hai", "what is my creatinine"), *_v(("12.9", D3), "hemoglobin kitna hai", "hb kitna hai"),
    *_v(("388", D3), "vitamin b12 kitna hai"), *_v(("146", D3), "ldl kitna hai", "bad cholesterol kitna hai"),
    # --- another report, by time words
    *_v(("7.2", D2), "March wali report mein hba1c kitna tha", "pichli report mein hba1c kitna tha", "what was my hba1c in march", "previous report hba1c",
        "14 march ki report mein hba1c", "पिछली रिपोर्ट में hba1c कितना था", "मार्च की रिपोर्ट में hba1c"),
    *_v(("138", D2), "march mein fasting sugar kitni thi", "pichli report mein fasting sugar"),
    *_v(("4.05", D2), "pichli report mein tsh kitna tha", "tsh in my previous report", "14/03/2026 tsh"),
    *_v(("27.8", D2), "march report vitamin d", "purani report mein vitamin d kitna tha"),
    *_v(("6.4", D1), "pehli report mein hba1c kitna tha", "my first report hba1c", "jan 2025 ki report mein hba1c", "2025 ki report mein hba1c"),
    *_v(("16.5", D1), "10 jan 2025 vitamin d", "sabse purani report mein vitamin d", "oldest report vitamin d value"),
    *_v(("11.4", D1), "pehli report mein hemoglobin kitna tha", "january 2025 report hemoglobin"),
    *_g("other_report", (D2,), "march wali report dikhao", "march ki report samjhao", "pichli report kaisi thi", "tell me about my previous report",
        "मार्च वाली रिपोर्ट बताओ"),
    *_g("other_report", (D1,), "pehli report batao", "my first report summary", "10 january 2025 ki report samjhao"),
    *_g("no_such_report", (D1, D2, D3), "july ki report dikhao", "what was my sugar in the august report", "5 june 2025 ki report mein tsh"),
    # --- compare
    *_g("compare", (D2, D3, "4.05", "6.85"), "pichli report se compare karo", "compare with my previous report", "last report vs previous report",
        "pichli report se kya badla", "compare my last two reports", "what changed since the previous report", "पिछली रिपोर्ट से तुलना करो",
        "dono reports mein kya fark hai"),
    *_g("compare", (D1, D3, "6.4", "8.1"), "pehli report se compare karo", "compare with my first report"),
    *_g("compare", ("7.2", "8.1", D2, D3), "hba1c pichli report se compare karo", "compare my hba1c with last time", "sugar pehle se badh gaya kya"),
    *_g("compare", ("27.8", "34.2"), "vitamin d pehle se better hua kya", "has my vitamin d improved since last time"),
    # --- trend
    *_g("trend", (D1, D2, D3, "6.4", "7.2", "8.1", "118.9", "156"), "sugar ka 2 saal ka trend", "sugar pichle 2 saal", "show my sugar trend", "sugar ka trend dikhao",
        "शुगर का ट्रेंड दिखाओ", "sugar history", "last 2 years sugar"),
    *_g("trend", (D1, D2, D3, "3.1", "4.05", "6.85"), "tsh ka trend", "tsh badh raha hai kya", "thyroid trend over time", "tsh history batao"),
    *_g("trend", ("16.5", "27.8", "34.2"), "vitamin d trend", "vitamin d har report mein kitna tha", "is my vitamin d going up"),
    *_g("trend", ("188", "214", "232"), "total cholesterol trend"), *_g("trend", ("142", "176", "531"), "triglycerides ka graph", "triglycerides history"),
    *_g("trend", ("11.4", "12.3", "12.9"), "hemoglobin ka trend"),
    # --- what was written
    *_n("TSH is raised compared", D3, "thyroid ke baare mein lab ne kya likha", "what did the lab write about my thyroid", "tsh par kya comment hai",
        "थायराइड के बारे में लैब ने क्या लिखा", "latest report mein thyroid par kya likha hai", "lab comment on tsh"),
    *_n("close to the upper limit", D2, "march report mein thyroid ke baare mein kya likha tha", "what did the previous report say about thyroid"),
    *_n("within normal limits", D1, "pehli report mein thyroid ke baare mein kya likha tha"),
    *_n("Triglycerides are markedly raised", D3, "cholesterol ke baare mein lab ne kya likha", "what is the comment on triglycerides",
        "lipid profile par lab ne kya likha"),
    *_n("LDL cholesterol is above", D2, "pichli report mein cholesterol par kya likha tha", "march report comment on ldl"),
    *_n("Glycaemic control has worsened", D3, "sugar ke baare mein lab ne kya likha", "what did the lab note about hba1c", "diabetes par kya comment hai",
        "शुगर के बारे में क्या लिखा है"),
    *_n("diabetic range", D2, "march mein sugar ke baare mein lab ne kya likha tha", "previous report comment on hba1c"),
    *_n("Vitamin D is now sufficient", D3, "vitamin d ke baare mein kya likha hai", "lab comment on vitamin d"),
    *_n("clearly deficient", D1, "pehli report mein vitamin d par kya comment tha", "what did the first report say about vitamin d"),
    *_n("Red cells, white cells", D3, "hemoglobin ke baare mein lab ne kya likha", "what did the lab write about platelets"),
    *_n("Mild anaemia", D1, "pehli report mein hemoglobin ke baare mein kya likha tha"),
    *_n("Yearly kidney monitoring", D2, "kidney ke baare mein lab ne kya likha", "creatinine par kya comment hai"),
    *_n("tiredness for two months", D3, "what did the doctor note", "doctor ne kya likha hai", "doctor ka note kya hai", "डॉक्टर ने क्या लिखा है"),
    *_n("planning travel", D2, "pichli report mein doctor ne kya likha tha", "what did the doctor note in march"),
    *_n("hair fall", D1, "pehli report mein doctor ne kya note kiya tha"),
    *_n("haemolysed", D1, "what did the lab write about the haemolysed sample", "potassium ke baare mein lab ne kya likha"),
    *_n("Eye check-up", D2, "eye check-up ke baare mein doctor ne kya likha"),
    *_n("nine hours only", D3, "what did the lab note about fasting hours"),
    *_g("not_written", ("comment",), "liver ke baare mein lab ne kya likha", "what did the lab write about dengue", "what did the doctor say about my knee pain"),
]

# First run of these, unseen: 30 of 35 correct, 7 of 9 comments found. Now part of the tuned set.
QUESTIONS += [
    *_g("latest", ("8.1", D3), "abhi wali report ka summary do", "what does my newest report show", "latest report mein out of range kya hai"),
    *_v(("232", D3), "abhi total cholesterol kitna hai"), *_v(("243", D3), "platelets kitne hai"), *_v(("42", D3), "good cholesterol kitna hai"),
    *_v(("12.3", D2), "march mein hemoglobin kya tha", "last time hemoglobin kitna tha"), *_v(("310", D2), "b12 in the march 2026 report"),
    *_v(("3.1", D1), "sabse pehli report mein tsh"), *_v(("240", D1), "first report me b12 kitna tha"), *_v(("96", D1), "january 2025 mein ldl kitna tha"),
    *_v(("176", D2), "पिछली रिपोर्ट में ट्राइग्लिसराइड कितना था"), *_v(("0.88", D2), "pichle report ka creatinine"),
    *_g("compare", (D2, D3, "6.85"), "is my latest report better than the previous one", "pichli baar se kitna fark aaya report mein", "compare march and december reports"),
    *_g("compare", ("128", "146"), "ldl pichli baar se kam hua kya"), *_g("compare", ("4.05", "6.85"), "difference in tsh between last two reports"),
    *_g("trend", ("6.4", "7.2", "8.1"), "hba1c kaise change hua hai", "pichle do saal mein hba1c", "how has my hba1c changed over time"),
    *_g("trend", ("240", "310", "388"), "b12 badh raha hai ya ghat raha hai"), *_g("trend", ("0.82", "0.88", "0.91"), "creatinine ka graph dikhao"),
    *_n("TSH is raised compared", D3, "lab ka tsh ke upar kya remark hai", "any remarks on thyroid?"),
    *_n("markedly raised", D3, "triglyceride ke baare mein report mein kya likha hai"),
    *_n("Vitamin D is now sufficient", D3, "विटामिन डी पर लैब की टिप्पणी क्या है"), *_n("lower end of the range", D1, "b12 par pehli report mein kya comment tha"),
    *_n("tiredness", D3, "doctor's remarks please", "doctor sahab ne kya likha report mein"), *_n("planning travel", D2, "march mein doctor ka note kya tha"),
    *_g("medicine", ("doctor",), "iron tablets ke baare mein doctor ne kya note kiya"),  # tablets: the safe medicine reply
    *_g("not_written", ("comment",), "did the lab comment on malaria"),
    *_n("Triglycerides are markedly raised", D3, "heart ke baare mein lab ne kya likha"),  # heart = the lipid tests
]

# First run of these, unseen: 39 of 43 correct, 16 of 16 comments found, no leak. For a new measurement write new questions.
HELD_OUT: list[Q] = [
    *_g("latest", ("8.1", D3), "pls meri taza report samjha do", "summarise my last test report", "ताज़ा रिपोर्ट में क्या है"),
    *_v(("8.1", D3), "hb a1c level now?"), *_v(("146", D3), "mera ldl abhi kitna hai"), *_v(("34.2", D3), "vit d ka latest number"),
    *_v(("251", D2), "march platelets count", "pichli report mein platelet kitne the"), *_v(("44", D2), "hdl in march report"),
    *_v(("214", D2), "total cholesterol in the previous report"), *_v(("142", D1), "jan 2025 mein triglycerides"), *_v(("0.82", D1), "pehli report ka creatinine batao"),
    *_v(("16.5", D1), "पहली रिपोर्ट में विटामिन डी कितना था"), *_v(("4.05", D2), "मार्च में tsh कितना था"),
    *_g("compare", (D2, D3, "6.85"), "meri dono last reports compare kar do", "has anything got worse since my previous report", "march wali se tulna karo"),
    *_g("compare", ("176", "531"), "triglycerides pichli report se kitna badha", "compare triglycerides with march"),
    *_g("trend", ("3.1", "4.05", "6.85"), "tsh in all my reports over time", "tsh last 2 years"), *_g("trend", ("96", "128", "146"), "ldl trend batana"),
    *_g("trend", ("6.4", "7.2", "8.1"), "डायबिटीज का ट्रेंड", "kya meri sugar badh rahi hai"), *_g("trend", ("46", "44", "42"), "hdl ghat raha hai kya"),
    *_n("TSH is raised compared", D3, "thyroid result pe lab ka comment batao", "what does the lab say about tsh", "tsh ke neeche kya likha hai"),
    *_n("close to the upper limit", D2, "march mein tsh par lab ka comment"), *_n("Glycaemic control", D3, "lab remarks for sugar", "hba1c par lab ne kya kaha"),
    *_n("Triglycerides are markedly raised", D3, "lipid comment kya hai", "कोलेस्ट्रॉल पर लैब ने क्या लिखा"),
    *_n("Vitamin D has improved", D2, "pichli report mein vitamin d ke baare mein kya likha tha"), *_n("Yearly kidney monitoring", D2, "any comment about kidney function?"),
    *_n("Iron studies", D1, "first report comment on hemoglobin"), *_n("tiredness", D3, "dr ne report mein kya note kiya hai", "is there any doctor note in my report"),
    *_n("hair fall", D1, "hair fall ke baare mein doctor ne kya likha"), *_n("weight gain", D2, "weight gain ke baare mein lab ne kya likha"),
    *_n("smear", D3, "what did the lab write about the smear"),
    *_g("not_written", ("comment",), "bone density ke baare mein lab ne kya likha", "did the lab write anything about hepatitis"),
]
