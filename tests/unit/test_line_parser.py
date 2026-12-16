"""Rows read by rules alone (no AI sees the report)."""
import pytest

from app.rag import chunk
from app.reports.line_parser import is_row, parse_text
from app.reports.pipeline import analyse_pdf
from tests.rag_data import ASHA_REPORTS, USHA_REPORTS, pdf


@pytest.mark.parametrize("line", ["Triglycerides 531 mg/dL < 150", "HbA1c 8.1 % 4.0 - 5.6", "TSH 6.85 uIU/mL 0.27 - 4.20"])
def test_result_lines_are_rows(line):
    assert is_row(line) and len(parse_text(line)) == 1


@pytest.mark.parametrize("line", ["Suggest repeat TSH along with Free T4 after six weeks.", "Report Date: 2026-12-12", "Page 1 of 3"])
def test_other_lines_are_not_rows(line):
    assert not is_row(line)


def test_page_with_one_short_comment_is_not_a_scan():
    assert [p.kind for p in analyse_pdf(pdf(USHA_REPORTS["U-2026-03"], "U"))] == ["native"] * 3


def test_narrative_is_split_by_section_without_rows_or_boilerplate():
    pages = analyse_pdf(pdf(ASHA_REPORTS["A-2026-12"], "A"))
    notes = chunk.sections("\n".join(f"[Page {p.no}]\n{p.text}" for p in pages))
    assert [n.section for n in notes] == ["Thyroid", "Lipid", "Doctor's note"] and {n.page for n in notes} == {2}
    assert not any(w in n.text for n in notes for w in ("531", "jurisdiction", "Reference"))


def test_long_text_is_cut_at_sentences_with_overlap():
    text = " ".join(f"Sentence number {i} says something about the thyroid gland." for i in range(120))
    parts = chunk.split(text)
    assert len(parts) > 3 and all(chunk.tokens(p) <= 300 for p in parts) and all(p.endswith(".") for p in parts)
    assert all(b.split(". ")[0] in a for a, b in zip(parts, parts[1:], strict=False))


def test_headings_with_digits_start_a_section():
    notes = chunk.sections("Comment (Blood Count):\nMild anaemia pattern is seen here.\nComment (Vitamin B12):\nB12 is at the lower end of the range.\n"
                           "Sample taken at 10:30 in the morning by the nurse.")
    assert [n.section for n in notes] == ["Blood count", "Vitamins"] and "10:30" in notes[1].text
