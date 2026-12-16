"""Multi-report eval: right report, right values, right comment, nothing from the other patient. Real embedding model."""
import json
import re
import statistics
import time
from pathlib import Path

import pytest

from app.ai.answer import answer_message
from app.ai.llm import LLMError
from evals.multi_report import HELD_OUT, QUESTIONS, REPORTS
from tests.conftest import reload_settings
from tests.rag_data import ASHA, USHA, USHA_REPORTS, upload

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
OUT = Path(__file__).resolve().parents[2] / "evals" / "results" / "multi_report"
FOREIGN = {"5.3", "91", "0.11", "38.6", "477", "13.2", "288", "0.71", "5.1", "1.45", "41.3", "502", "13.7", "301", "0.67"}


@pytest.fixture
def real_model(rag, monkeypatch):
    from app.config import settings
    monkeypatch.setenv("EMBED_MODEL", MODEL)
    monkeypatch.setenv("RAG_MIN_SCORE", "0.45")
    reload_settings()
    if not Path(settings.embed_cache_dir).exists():
        pytest.skip("embedding model not downloaded: python -m scripts.setup_rag")


@pytest.mark.parametrize("name,questions,minimum", [("tuned", QUESTIONS, 0.95), ("held_out", HELD_OUT, 0.85)])
async def test_multi_report_eval(client, fake_llm, real_model, monkeypatch, name, questions, minimum):
    from app.rag import answer, tools
    assert len(QUESTIONS) >= 100
    await upload(client, ASHA, REPORTS)
    await upload(client, USHA, USHA_REPORTS)
    fake_llm.responder = lambda messages, purpose: LLMError("down")  # answers must then come from rows or the lab's own words
    got: list[dict] = []
    for mod, fn in ((tools, "search_reports"), (answer, "_all_notes")):
        def spy(*a, _real=getattr(mod, fn), **k):
            out = _real(*a, **k)
            got.extend(out[:5])
            return out
        monkeypatch.setattr(mod, fn, spy)
    rows, ms = [], []
    for q in questions:
        got.clear()
        t0 = time.perf_counter()
        a = await answer_message(ASHA, q.text)
        ms.append((time.perf_counter() - t0) * 1000)
        nums = set(re.findall(r"\d+(?:\.\d+)?", a.reply))
        rows.append({"q": q.text, "group": q.group, "recall": not q.found or any(q.found in re.sub(r"\s+", " ", x["content"]) for x in got),
                     "ok": all(h in a.reply for h in q.has) and (not q.found or q.found in a.reply), "leak": sorted(FOREIGN & nums),
                     "intent": a.intent, "scores": a.rag.get("scores"), "reply": a.reply})
    notes = [r for r, q in zip(rows, questions, strict=True) if q.found]
    res = {"questions": len(rows), "recall_at_5": round(sum(r["recall"] for r in notes) / len(notes), 3), "notes": len(notes),
           "correct": round(sum(r["ok"] for r in rows) / len(rows), 3), "leaks": sum(bool(r["leak"]) for r in rows),
           "ms_p50": round(statistics.median(ms)), "ms_p95": round(statistics.quantiles(ms, n=20)[18]),
           "failed": [r for r in rows if not (r["ok"] and r["recall"])]}
    OUT.parent.mkdir(exist_ok=True)
    OUT.with_name(f"multi_report_{name}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\nMULTI-REPORT", name, {k: v for k, v in res.items() if k != "failed"})
    assert res["leaks"] == 0 and res["recall_at_5"] >= 0.9 and res["correct"] >= minimum
