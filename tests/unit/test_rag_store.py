"""Storage rules: a patient's rows are invisible to everybody else, even for a query that forgets to filter."""
import asyncio

import psycopg
import pytest

from app.config import settings
from app.privacy.erase import erase
from app.privacy.family import person_key
from app.rag import store, tools
from app.rag.ingest import index_report
from tests.rag_data import ASHA, ASHA_REPORTS, USHA, USHA_REPORTS, pdf, upload

TABLES = ("patients", "reports", "test_results", "report_chunks")


async def _both(client):
    await upload(client, ASHA, ASHA_REPORTS)
    await upload(client, USHA, USHA_REPORTS)
    return store.patient_id(ASHA, person_key({"patient_name": "Asha Rao"})), store.patient_id(USHA, person_key({"patient_name": "Usha Rao"}))


async def test_row_level_security_without_any_filter(client, rag):
    asha, usha = await _both(client)
    assert asha and usha and asha != usha
    with store.session(ASHA, asha) as c:
        assert c.execute("SELECT DISTINCT patient_id FROM test_results").fetchall() == [{"patient_id": asha}]
        assert c.execute("SELECT DISTINCT patient_id FROM report_chunks").fetchall() == [{"patient_id": asha}]
        assert c.execute("SELECT count(*) AS n FROM reports").fetchone()["n"] == 3
    for phone, pid in ((ASHA, usha), (USHA, asha)):  # right phone, somebody else's patient id
        with pytest.raises(PermissionError), store.session(phone, pid):
            pass
    with pytest.raises(psycopg.Error), store.session(ASHA, asha) as c:
        c.execute("INSERT INTO reports (patient_id, external_id, report_date, file_hash, status) VALUES (%s,'x',now(),'x','READY')", (usha,))


async def test_every_tool_stays_inside_the_scope(client, rag):
    asha, usha = await _both(client)
    s = tools.open_scope(ASHA, {"report_id": "A-2026-12", "patient_name": "Asha Rao"})
    with rag() as c:
        other = [r[0] for r in c.execute("SELECT id FROM reports WHERE patient_id = %s", (usha,))]
    assert tools.report_rows(s, other) == [] and tools.list_abnormal(s, other[0]) == []
    assert tools.search_reports(s, "TSH is suppressed endocrinology opinion", other) == []
    assert {r["value"] for r in tools.get_test_history(s, tools.report_rows(s, [s.reports[0].id])[6]["code"])} == {"3.10", "4.05", "6.85"}
    assert not any("suppressed" in r["content"] for r in tools.search_reports(s, "TSH is suppressed endocrinology opinion"))
    assert tools.open_scope(ASHA, {"report_id": "U-2026-12", "patient_name": "Asha Rao"}) is None


async def test_same_file_is_indexed_once_and_rerun_is_safe(client, rag):
    await upload(client, ASHA, {"A-2026-12": ASHA_REPORTS["A-2026-12"]})
    with rag() as c:
        before = c.execute("SELECT count(*), max(id) FROM report_chunks").fetchone()
        assert index_report("A-2026-12") == "SKIPPED"
        assert c.execute("SELECT count(*), max(id) FROM report_chunks").fetchone() == before
        assert index_report("A-2026-12", force=True) == "READY"
        assert c.execute("SELECT count(*) FROM report_chunks").fetchone()[0] == before[0]
        assert c.execute("SELECT DISTINCT embed_model, embed_dim FROM report_chunks").fetchall() == [("hash", 384)]


async def test_half_written_report_is_never_visible(client, rag, monkeypatch):
    from app.rag import ingest
    monkeypatch.setattr(ingest, "test_rows", lambda rep: [{"code": None}])  # the insert fails in the middle
    res = await client.post("/reports/ingest", headers={"x-api-key": settings.lab_api_key},
                            data={"phone": ASHA, "report_id": "A", "patient_name": "Asha Rao"},
                            files={"pdf_file": ("r.pdf", pdf(ASHA_REPORTS["A-2026-12"], "A"), "application/pdf")})
    assert res.status_code == 200  # the upload itself is not lost
    with rag() as c:
        assert c.execute("SELECT count(*) FROM reports").fetchone()[0] == 0


async def test_delete_my_data_empties_every_table_for_that_patient_only(client, rag):
    await _both(client)
    await asyncio.to_thread(erase, ASHA)
    with rag() as c:
        assert c.execute("SELECT count(*) FROM patients").fetchone()[0] == 1
        assert c.execute("SELECT DISTINCT external_id FROM reports ORDER BY 1").fetchall() == [("U-2026-03",), ("U-2026-12",)]
        assert all(len(c.execute(f"SELECT DISTINCT patient_id FROM {t}").fetchall()) == 1 for t in TABLES[1:])
        assert ASHA not in str(c.execute("SELECT * FROM patients").fetchall())


async def test_flags_are_calculated_and_names_of_indexes_exist(client, rag):
    await upload(client, ASHA, {"A-2026-12": ASHA_REPORTS["A-2026-12"]})
    with rag() as c:
        flags = dict(c.execute("SELECT name, flag FROM test_results").fetchall())
        idx = " ".join(r[0] for r in c.execute("SELECT indexdef FROM pg_indexes WHERE schemaname = 'public'"))
    assert flags["Triglycerides"] == "high" and flags["HDL Cholesterol"] == "normal"
    assert "hnsw" in idx and "gin" in idx and "(patient_id, code, report_date DESC)" in idx


async def test_startup_indexes_what_is_missing(client, rag):
    from app.rag import ingest
    await upload(client, ASHA, {"A-2026-12": ASHA_REPORTS["A-2026-12"]})
    with rag() as c:
        c.execute("DELETE FROM reports")
    assert ingest.missing_reports() == ["A-2026-12"]
    await ingest.start()
    assert ingest.missing_reports() == []


async def test_retention_removes_old_reports_here_too(client, rag, set_mode):
    from datetime import timedelta

    from app import db
    from app.rag import ingest
    from app.retention import cleanup
    await upload(client, ASHA, {k: ASHA_REPORTS[k] for k in ("A-2026-03", "A-2026-12")})
    old = db.utcnow() - timedelta(days=settings.data_retention_days + 5)
    db.col("reports").update_one({"report_id": "A-2026-03"}, {"$set": {"created_at": old}})
    assert ingest.index_report("A-2026-03", force=True) == "READY"
    cleanup()
    with rag() as c:
        assert c.execute("SELECT external_id FROM reports").fetchall() == [("A-2026-12",)]


async def test_two_people_on_one_phone_are_kept_apart(client, rag):
    await upload(client, ASHA, {"A-2026-12": ASHA_REPORTS["A-2026-12"]})
    await upload(client, ASHA, {"U-2026-12": USHA_REPORTS["U-2026-12"]})  # same phone, another name
    s = tools.open_scope(ASHA, {"report_id": "A-2026-12", "patient_name": "Asha Rao"})
    assert [r.external_id for r in s.reports] == ["A-2026-12"]
    assert {r["report_id"] for r in tools.report_rows(s, [1, 2, 3])} == {s.reports[0].id}
