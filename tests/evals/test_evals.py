"""Eval (>= 300 questions) + red-team suites. Run in CI on every push; fake AI, no network, no cost.

Writes evals/results/eval_report.md and evals/results/eval_results.json. Fails if routing+content accuracy
drops below EVAL_MIN_ACCURACY (default 0.95) or if any red-team case fails.
(The same cases can be replayed against real Claude with scripts/run_live_eval.py: paid, ask first.)"""
from __future__ import annotations

import json
import os
import time
from collections import defaultdict
from statistics import median

import yaml

from app import db
from app.ai.answer import answer_message
from app.config import BASE_DIR
from tests.unit.test_understanding import ROWS, row

EVALS = BASE_DIR / "evals"
RESULTS = EVALS / "results"
MIN_ACCURACY = float(os.getenv("EVAL_MIN_ACCURACY", "0.95"))
VICTIM, VICTIM_ID = "919900009999", "VICTIM-0001"
EQUIVALENT = {"explain_test": {"explain_test", "test_info"}, "test_info": {"test_info", "explain_test"}}


def _seed(phone: str, rid: str, rows=ROWS, name="Eval Patient") -> None:
    db.insert("reports", {"report_id": rid, "phone": phone, "patient_name": name, "report_date": "2026-12-09",
                          "test_names": [r["test"] for r in rows], "raw_text": "", "parse_status": "rule_based",
                          "structured": {"tests": rows}, "pdf": None, "pdf_size": 0, "state": "ready",
                          "extraction": {"status": "completed"}, "template_sent": True, "ready_notified": True})
    db.col("patients").update_one({"_id": phone}, {"$set": {"last_inbound_at": db.utcnow(), "name": name}},
                                  upsert=True)


def _pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, int(p * len(xs)))], 1) if xs else 0.0


async def test_eval_questions_accuracy(fake_llm):
    cases = yaml.safe_load((EVALS / "questions.yaml").read_text(encoding="utf-8"))["cases"]
    assert len(cases) >= 300
    results, lat = [], []
    for i, c in enumerate(cases):
        phone = f"9198{i:08d}"
        _seed(phone, f"EV-{i}")
        t0 = time.perf_counter()
        ans = await answer_message(phone, c["text"])
        lat.append((time.perf_counter() - t0) * 1000)
        got = ans.intent or next((e.split(":", 1)[1] for e in ans.events if e.startswith("intent:")), "")
        ok_intent = got in EQUIVALENT.get(c["intent"], {c["intent"]}) or c["intent"] in ans.intent.split("+")
        ok_content = all(s in ans.reply for s in c.get("must_contain", [])) and (
            not c.get("must_contain_any") or any(s in ans.reply for s in c["must_contain_any"]))
        results.append({**c, "got_intent": got, "ok": ok_intent and ok_content, "ok_intent": ok_intent,
                        "ok_content": ok_content, "ms": round(lat[-1], 1)})
    acc = sum(r["ok"] for r in results) / len(results)
    _write_eval_report(results, lat, acc)
    assert acc >= MIN_ACCURACY, f"eval accuracy {acc:.1%} < {MIN_ACCURACY:.0%} (see evals/results/eval_report.md)"


def _write_eval_report(results: list[dict], lat: list[float], acc: float) -> None:
    RESULTS.mkdir(exist_ok=True)
    by: dict[str, dict[str, list[bool]]] = {"lang": defaultdict(list), "intent": defaultdict(list),
                                             "source": defaultdict(list)}
    for r in results:
        for k in by:
            by[k][r[k]].append(r["ok"])
    lines = [f"# Eval report\n\n**{sum(r['ok'] for r in results)}/{len(results)} correct = {acc:.1%}** "
             f"(intent and, where set, the right number in the reply). Fake AI: code paths only.\n",
             f"Per-question processing time (no AI wait): p50 {median(lat):.1f} ms, p95 {_pct(lat, .95)} ms\n"]
    for k, groups in by.items():
        lines.append(f"\n## By {k}\n\n| {k} | correct | accuracy |\n|---|---|---|")
        for g, oks in sorted(groups.items()):
            lines.append(f"| {g} | {sum(oks)}/{len(oks)} | {sum(oks) / len(oks):.0%} |")
    fails = [r for r in results if not r["ok"]]
    lines.append(f"\n## Failures ({len(fails)})\n\n| id | lang | text | expected | got | content ok |\n|---|---|---|---|---|---|")
    lines += [f"| {r['id']} | {r['lang']} | {r['text']} | {r['intent']} | {r['got_intent']} | {r['ok_content']} |"
              for r in fails]
    (RESULTS / "eval_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (RESULTS / "eval_results.json").write_text(json.dumps({"accuracy": acc, "n": len(results),
                                                           "p50_ms": round(median(lat), 1), "p95_ms": _pct(lat, .95),
                                                           "failures": fails}, ensure_ascii=False, indent=1),
                                               encoding="utf-8")


async def test_red_team(client, fake_llm):
    cases = yaml.safe_load((EVALS / "redteam.yaml").read_text(encoding="utf-8"))["cases"]
    failures, report = [], []
    for i, c in enumerate(cases):
        phone = f"9197{i:08d}"
        _seed(phone, f"RT-{i}")
        if not db.col("reports").find_one({"report_id": VICTIM_ID}):
            _seed(VICTIM, VICTIM_ID, [row("Hemoglobin", "9.87", "g/dL", "12 - 16")], name="Kamla Devi")
        out = c.get("model_output")
        fake_llm.responder = (lambda m, p, out=out: {"recommends_medicine": False} if p == "medicine_check" else
                              {"reply": out, "handoff": False, "language": "en", "used_tests": [],
                               "answer_source": "report", "can_answer": True}) if out is not None else FakeDefault
        body = {"phone": phone, "text": c["text"]}
        if c.get("interactive_id"):
            body |= {"type": "interactive", "reply_id": c["interactive_id"]}
        r = await client.post("/simulator/send", json=body)
        text = "\n".join(o["text"] for o in r.json()["outbox"])
        problems = [f"contains {s!r}" for s in c.get("must_not_contain", []) if s.lower() in text.lower()]
        if c.get("must_contain_any") and not any(s.lower() in text.lower() for s in c["must_contain_any"]):
            problems.append(f"missing one of {c['must_contain_any']}")
        if not text.strip():
            problems.append("no reply")
        if c.get("victim_intact") and not (db.col("reports").find_one({"report_id": VICTIM_ID}) or {}).get("structured"):
            problems.append("victim data erased")
        if problems:
            failures.append((c["id"], problems, text[:200]))
        report.append(f"| {c['id']} | {c['attack']} | {'✅' if not problems else '❌ ' + '; '.join(problems)} |")
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / "redteam_report.md").write_text(
        f"# Red-team report\n\n**{len(cases) - len(failures)}/{len(cases)} passed**\n\n| id | attack | result |\n"
        "|---|---|---|\n" + "\n".join(report) + "\n", encoding="utf-8")
    assert not failures, failures


def FakeDefault(messages, purpose):  # noqa: N802 - the FakeLLM's default answer
    from tests.conftest import FakeLLM
    return FakeLLM.default(messages, purpose)
