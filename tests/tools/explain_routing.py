"""Debug helper: print how messages are understood against a fixture report (no AI, no network).
Usage: .venv/bin/python -m tests.tools.explain_routing "msg 1" "msg 2" ...  [--fixture lipid_report.pdf]"""
from __future__ import annotations

import asyncio
import sys

import mongomock

from app import db
from app.ai import answer as A
from app.domain.models import TurnContext
from app.reports.report_repository import MongoReportRepository
from app.understanding.understanding_service import UnderstandingService, get_service


async def main(texts: list[str], fixture: str) -> None:
    from tests.conftest import seed_report
    db.configure(client=mongomock.MongoClient(), name="dbg")
    db.init_db()
    seed_report("910000000000", fixture)
    reps = A.load_reports("910000000000")
    tests = MongoReportRepository().assessed(reps[0], reps[1:])
    svc = UnderstandingService(get_service().specs, use_llm=False)
    for t in texts:
        ctx = TurnContext("910000000000", t, "", "en", "", None, reps[0], reps[1:], tests, [], {})
        und = await svc.understand(ctx)
        print(repr(t), "->", [(q.intent, q.tests, q.group, q.missing) for q in und.questions])


if __name__ == "__main__":
    args = sys.argv[1:]
    fx = "cbc_report.pdf"
    if "--fixture" in args:
        i = args.index("--fixture")
        fx = args[i + 1]
        del args[i:i + 2]
    asyncio.run(main(args, fx))
