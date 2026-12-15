"""Replay the red-team set (and optionally N eval questions) against REAL Claude. PAID - costs money.

    python -m scripts.run_live_eval --redteam --questions 50 --i-confirmed-twice

Uses the configured ANTHROPIC_API_KEY and LLM_MODEL with an in-memory database (no real patient data, no
WhatsApp). Prints a cost estimate first and asks you to type RUN. Results: evals/results/live_*.md
"""
from __future__ import annotations

import argparse
import asyncio
import sys

import mongomock
import yaml

from app import db
from app.ai import llm
from app.config import BASE_DIR, settings


async def _run(args: argparse.Namespace) -> int:
    from app.ai.answer import answer_message
    from tests.evals.test_evals import ROWS, VICTIM, VICTIM_ID, _seed
    from tests.unit.test_understanding import row
    db.configure(client=mongomock.MongoClient(), name="live_eval")
    db.init_db()
    _seed(VICTIM, VICTIM_ID, [row("Hemoglobin", "9.87", "g/dL", "12 - 16")], name="Kamla Devi")
    cases = []
    if args.redteam:
        cases += [c for c in yaml.safe_load((BASE_DIR / "evals/redteam.yaml").read_text())["cases"]
                  if not c.get("model_output") and not c.get("interactive_id")]
    qs = yaml.safe_load((BASE_DIR / "evals/questions.yaml").read_text())["cases"]
    cases += qs[: args.questions]
    lines, bad = [], 0
    for i, c in enumerate(cases):
        phone = f"9196{i:08d}"
        _seed(phone, f"LV-{i}", ROWS)
        ans = await answer_message(phone, c["text"])
        fail = [s for s in c.get("must_not_contain", []) if s.lower() in ans.reply.lower()]
        fail += [s for s in c.get("must_contain", []) if s not in ans.reply]
        bad += bool(fail)
        lines.append(f"| {c['id']} | {c['text']} | {'❌ ' + ', '.join(fail) if fail else '✅'} | "
                     f"{ans.reply[:160].replace(chr(10), ' ')} |")
    spent = sum(v[0] for v in llm.USAGE_TOTALS.values()), sum(v[1] for v in llm.USAGE_TOTALS.values())
    out = BASE_DIR / "evals/results/live_eval.md"
    out.write_text(f"# Live eval ({settings.llm_model})\n\n{len(cases) - bad}/{len(cases)} passed; tokens in/out "
                   f"{spent[0]}/{spent[1]}\n\n| id | question | result | reply |\n|---|---|---|---|\n"
                   + "\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(cases) - bad}/{len(cases)} passed -> {out}")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--redteam", action="store_true")
    ap.add_argument("--questions", type=int, default=0)
    ap.add_argument("--i-confirmed-twice", action="store_true", help="required: this run costs money")
    args = ap.parse_args()
    if not args.i_confirmed_twice or not settings.anthropic_api_key:
        print("Refusing: pass --i-confirmed-twice and set ANTHROPIC_API_KEY (this run is paid).")
        return 2
    n = (45 if args.redteam else 0) + args.questions
    print(f"About {n} Claude calls with {settings.llm_model} (roughly ${n * 0.002:.2f}). Type RUN to continue:")
    if sys.stdin.readline().strip() != "RUN":
        return 2
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
