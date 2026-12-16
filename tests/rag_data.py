"""Synthetic reports for the multi-report tests and evals: one patient (Asha), three PDFs, two labs with different units;
and Usha, whose reports look almost the same but have other values."""
from __future__ import annotations

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ASHA, USHA = "919900000701", "919900000702"
DISCLAIMER = ["Terms and conditions", "Disclaimer: this report is not valid for medico-legal purposes. All disputes are subject to the jurisdiction "
              "of local courts.", "Methodology: results were measured by standard methods on calibrated analysers. NABL accreditation applies to "
              "the listed tests only.", "For customer care call our toll free number."]


def report(values: dict, notes: list[tuple[str, str]], *, date: str, name: str, lab: str = "My Smart Lab", mmol: bool = False) -> dict:
    v = values
    glucose = ("Fasting Blood Sugar", v["fbs"], "mmol/L" if mmol else "mg/dL", "3.9 - 5.6" if mmol else "70 - 100")
    return {"date": date, "name": name, "lab": lab, "notes": notes, "sections": {
        "Diabetes Profile": [("HbA1c", v["a1c"], "%", "4.0 - 5.6"), glucose],
        "Lipid Profile": [("Total Cholesterol", v["chol"], "mg/dL", "< 200"), ("LDL Cholesterol", v["ldl"], "mg/dL", "< 100"),
                          ("HDL Cholesterol", v["hdl"], "mg/dL", "> 40"), ("Triglycerides", v["tg"], "mg/dL", "< 150")],
        "Thyroid Profile": [("TSH", v["tsh"], "uIU/mL", v.get("tsh_ref", "0.27 - 4.20"))],
        "Vitamins": [("Vitamin D 25 Hydroxy", v["vitd"], "ng/mL", "30 - 100"), ("Vitamin B12", v["b12"], "pg/mL", "211 - 911")],
        "Complete Blood Count": [("Hemoglobin", v["hb"], "g/dL", "12.0 - 15.0"), ("Platelet Count", v["plt"], "thou/mm3", "150 - 410")],
        "Kidney Function": [("Serum Creatinine", v["creat"], "mg/dL", "0.50 - 1.10")]}}


ASHA_REPORTS = {
    "A-2025-01": report(
        dict(a1c="6.4", fbs="6.6", chol="188", ldl="96", hdl="46", tg="142", tsh="3.10", vitd="16.5", b12="240", hb="11.4", plt="265", creat="0.82"),
        [("Comment (Vitamin D)", "Vitamin D is clearly deficient. Regular morning sunlight is advised and the level should be checked again after three months."),
         ("Comment (Blood Count)", "Mild anaemia pattern is seen. Iron studies may be considered by the treating physician.")],
        date="2025-01-10", name="Asha Rao", lab="City Diagnostics", mmol=True),
    "A-2026-03": report(
        dict(a1c="7.2", fbs="138", chol="214", ldl="128", hdl="44", tg="176", tsh="4.05", vitd="27.8", b12="310", hb="12.3", plt="251", creat="0.88"),
        [("Comment (Diabetes)", "HbA1c has risen into the diabetic range. Please correlate clinically and repeat HbA1c after three months."),
         ("Comment (Lipid)", "LDL cholesterol is above the desirable level. A low-fat diet and regular exercise are suggested.")],
        date="2026-03-14", name="Asha Rao"),
    "A-2026-12": report(
        dict(a1c="8.1", fbs="156", chol="232", ldl="146", hdl="42", tg="531", tsh="6.85", vitd="34.2", b12="388", hb="12.9", plt="243", creat="0.91"),
        [("Comment (Thyroid)", "TSH is raised compared with the earlier sample. Suggest repeat TSH along with Free T4 after six weeks."),
         ("Comment (Lipid)", "Triglycerides are markedly raised. A repeat test after twelve hours of fasting is recommended to confirm."),
         ("Doctor's note", "Patient reports tiredness for two months. Review in the clinic with this report and bring the previous reports.")],
        date="2026-12-12", name="Asha Rao")}

USHA_REPORTS = {
    "U-2026-03": report(
        dict(a1c="5.1", fbs="87", chol="171", ldl="83", hdl="58", tg="97", tsh="1.45", vitd="41.3", b12="502", hb="13.7", plt="301", creat="0.67"),
        [("Comment (Diabetes)", "HbA1c is within the normal range. No further testing is needed this year.")], date="2026-03-14", name="Usha Rao"),
    "U-2026-12": report(
        dict(a1c="5.3", fbs="91", chol="179", ldl="89", hdl="55", tg="103", tsh="0.11", vitd="38.6", b12="477", hb="13.2", plt="288", creat="0.71"),
        [("Comment (Thyroid)", "TSH is suppressed. Suggest Free T3 and Free T4 and an endocrinology opinion.")], date="2026-12-12", name="Usha Rao")}


def pdf(r: dict, report_id: str) -> bytes:
    st, buf = getSampleStyleSheet(), io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4)
    story = [Paragraph(f"<b>{r['lab']}</b>", st["Title"]),
             Paragraph(f"Patient Name: {r['name']} &nbsp;&nbsp; Report ID: {report_id}", st["Normal"]),
             Paragraph(f"Age / Sex: 46 Y / Female &nbsp;&nbsp; Report Date: {r['date']}", st["Normal"]), Spacer(1, 10)]
    for title, rows in r["sections"].items():
        story.append(Paragraph(f"<b>{title}</b>", st["Heading4"]))
        t = Table([["Test Name", "Result", "Unit", "Reference Range"], *map(list, rows)], colWidths=[170, 70, 90, 120])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.grey)]))
        story += [t, Spacer(1, 6)]
    story.append(PageBreak())
    for head, text in r["notes"]:
        story += [Paragraph(f"{head}:", st["Heading4"]), Paragraph(text, st["Normal"]), Spacer(1, 8)]
    story.append(PageBreak())
    story += [Paragraph(x, st["Normal"]) for x in DISCLAIMER]
    doc.build(story)
    return buf.getvalue()


async def upload(client, phone: str, reports: dict[str, dict]) -> None:
    from app.config import settings
    for rid, r in reports.items():
        res = await client.post("/reports/ingest", headers={"x-api-key": settings.lab_api_key},
                                data={"phone": phone, "report_id": rid, "patient_name": r["name"], "report_date": r["date"]},
                                files={"pdf_file": ("r.pdf", pdf(r, rid), "application/pdf")})
        assert res.status_code == 200, res.text
        assert res.json()["tests_found"] == 12, res.json()
