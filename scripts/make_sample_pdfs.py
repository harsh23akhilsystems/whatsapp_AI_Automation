"""Generate realistic *synthetic* lab report PDFs for testing.

All names are fake; phones use the test range 9199000000xx.
Writes PDFs + manifest.json to tests/fixtures/reports/.

    python scripts/make_sample_pdfs.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

OUT = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "reports"

# (test, value, unit, reference_range, flag)
CBC_LOW = [
    ("Hemoglobin", "11.2", "g/dL", "13.0 - 17.0", "L"),
    ("Total RBC Count", "4.1", "million/cumm", "4.5 - 5.5", "L"),
    ("Total WBC Count", "7800", "cells/cumm", "4000 - 11000", ""),
    ("Platelet Count", "245000", "cells/cumm", "150000 - 410000", ""),
    ("Packed Cell Volume (PCV)", "36.5", "%", "40 - 50", "L"),
    ("MCV", "79.4", "fL", "83 - 101", "L"),
    ("MCH", "27.3", "pg", "27 - 32", ""),
    ("MCHC", "30.7", "g/dL", "31.5 - 34.5", "L"),
    ("Neutrophils", "62", "%", "40 - 80", ""),
    ("Lymphocytes", "30", "%", "20 - 40", ""),
]

LIPID_HIGH = [
    ("Total Cholesterol", "242", "mg/dL", "< 200", "H"),
    ("Triglycerides", "210", "mg/dL", "< 150", "H"),
    ("HDL Cholesterol", "38", "mg/dL", "> 40", "L"),
    ("LDL Cholesterol", "162", "mg/dL", "< 100", "H"),
    ("VLDL Cholesterol", "42", "mg/dL", "< 30", "H"),
    ("Total Cholesterol / HDL Ratio", "6.37", "ratio", "< 5.0", "H"),
]

THYROID_HIGH_TSH = [
    ("T3, Total", "1.12", "ng/mL", "0.80 - 2.00", ""),
    ("T4, Total", "7.9", "ug/dL", "5.1 - 14.1", ""),
    ("TSH (Ultrasensitive)", "6.85", "uIU/mL", "0.27 - 4.20", "H"),
]

DIABETES_HIGH = [
    ("Fasting Blood Sugar (FBS)", "128", "mg/dL", "70 - 100", "H"),
    ("Post Prandial Blood Sugar (PPBS)", "186", "mg/dL", "< 140", "H"),
    ("HbA1c (Glycated Hemoglobin)", "6.9", "%", "4.0 - 5.6", "H"),
    ("Estimated Average Glucose (eAG)", "151", "mg/dL", "< 117", "H"),
]


def full_panel(hb, fbs, a1c, chol, ldl, hdl, tg, tsh, creat):
    def f(val, lo=None, hi=None):
        v = float(val)
        if lo is not None and v < lo:
            return "L"
        if hi is not None and v > hi:
            return "H"
        return ""

    return {
        "Complete Blood Count": [
            ("Hemoglobin", hb, "g/dL", "13.0 - 17.0", f(hb, 13.0, 17.0)),
            ("Total WBC Count", "6900", "cells/cumm", "4000 - 11000", ""),
            ("Platelet Count", "238000", "cells/cumm", "150000 - 410000", ""),
        ],
        "Diabetes Profile": [
            ("Fasting Blood Sugar (FBS)", fbs, "mg/dL", "70 - 100", f(fbs, 70, 100)),
            ("HbA1c (Glycated Hemoglobin)", a1c, "%", "4.0 - 5.6", f(a1c, 4.0, 5.6)),
        ],
        "Lipid Profile": [
            ("Total Cholesterol", chol, "mg/dL", "< 200", f(chol, None, 199.99)),
            ("LDL Cholesterol", ldl, "mg/dL", "< 100", f(ldl, None, 99.99)),
            ("HDL Cholesterol", hdl, "mg/dL", "> 40", f(hdl, 40.01, None)),
            ("Triglycerides", tg, "mg/dL", "< 150", f(tg, None, 149.99)),
        ],
        "Thyroid Profile": [
            ("TSH (Ultrasensitive)", tsh, "uIU/mL", "0.27 - 4.20", f(tsh, 0.27, 4.20)),
        ],
        "Kidney Function": [
            ("Serum Creatinine", creat, "mg/dL", "0.70 - 1.30", f(creat, 0.70, 1.30)),
        ],
    }


REPORTS = [
    dict(file="full_checkup_normal.pdf", report_id="RPT-1001", name="Rohan Verma", age="34 Y / Male",
         date="2026-12-08", title="Comprehensive Health Checkup",
         sections=full_panel("14.6", "92", "5.3", "176", "98", "52", "120", "2.10", "0.92")),
    dict(file="cbc_report.pdf", report_id="RPT-1002", name="Kavita Nair", age="29 Y / Female",
         date="2026-12-09", title="Complete Blood Count (CBC)",
         sections={"Complete Blood Count": CBC_LOW}),
    dict(file="lipid_report.pdf", report_id="RPT-1003", name="Suresh Iyer", age="52 Y / Male",
         date="2026-12-09", title="Lipid Profile",
         sections={"Lipid Profile": LIPID_HIGH}),
    dict(file="thyroid_report.pdf", report_id="RPT-1004", name="Meena Gupta", age="41 Y / Female",
         date="2026-12-10", title="Thyroid Profile (T3, T4, TSH)",
         sections={"Thyroid Profile": THYROID_HIGH_TSH}),
    dict(file="diabetes_report.pdf", report_id="RPT-1005", name="Rajesh Kumar", age="48 Y / Male",
         date="2026-12-10", title="Diabetes Profile",
         sections={"Diabetes Profile": DIABETES_HIGH}),
    dict(file="full_checkup_old.pdf", report_id="RPT-0901", name="Anil Mehta", age="58 Y / Male",
         date="2026-10-12", title="Comprehensive Health Checkup",
         sections=full_panel("12.8", "118", "6.4", "228", "148", "41", "182", "3.10", "1.08")),
    dict(file="full_checkup_new.pdf", report_id="RPT-1006", name="Anil Mehta", age="58 Y / Male",
         date="2026-12-11", title="Comprehensive Health Checkup",
         sections=full_panel("13.4", "106", "6.1", "205", "131", "44", "158", "2.90", "1.02")),
]


def build_pdf(spec: dict, path: Path, lab_name: str = "My Smart Lab") -> None:
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm,
                            title=f"{spec['title']} - {spec['report_id']}")
    story = [
        Paragraph(f"<b>{lab_name} - Diagnostics</b>", styles["Title"]),
        Paragraph("NABL-style synthetic sample report - FOR TESTING ONLY", styles["Normal"]),
        Spacer(1, 4 * mm),
    ]
    info = [
        ["Patient Name:", spec["name"], "Report ID:", spec["report_id"]],
        ["Age / Sex:", spec["age"], "Report Date:", spec["date"]],
        ["Referred By:", "Self", "Sample Type:", "Blood"],
    ]
    t = Table(info, colWidths=[28 * mm, 60 * mm, 28 * mm, 60 * mm])
    t.setStyle(TableStyle([("FONTSIZE", (0, 0), (-1, -1), 9)]))
    story += [t, Spacer(1, 5 * mm), Paragraph(f"<b>{spec['title']}</b>", styles["Heading2"])]

    for section, rows in spec["sections"].items():
        story.append(Paragraph(f"<b>{section}</b>", styles["Heading4"]))
        data = [["Test Name", "Result", "Unit", "Reference Range", "Flag"]] + [list(r) for r in rows]
        tbl = Table(data, colWidths=[70 * mm, 22 * mm, 30 * mm, 38 * mm, 14 * mm])
        tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dfe9f3")),
            ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
        ]))
        story += [tbl, Spacer(1, 4 * mm)]

    story += [Paragraph("*** End of Report ***  Results should be correlated clinically.", styles["Italic"])]
    doc.build(story)


def main(out_dir: Path = OUT) -> list[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for spec in REPORTS:
        p = out_dir / spec["file"]
        build_pdf(spec, p)
        manifest.append({k: spec[k] for k in ("file", "report_id", "name", "date", "title")})
        print(f"wrote {p.relative_to(out_dir.parent.parent.parent)}")
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else OUT)
