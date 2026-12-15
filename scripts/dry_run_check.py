"""Full flow in WHATSAPP_MODE=dry_run: prints the exact Meta requests live mode would send.

    python scripts/dry_run_check.py [--phone 91XXXXXXXXXX] [--pdf path.pdf] [--question "Is my sugar normal?"]

Runs in-process against a throwaway database. Sends NOTHING to Meta and never
touches the live budget. Uses your .env for template name, phone number id, etc.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


async def main() -> int:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
    ap = argparse.ArgumentParser()
    ap.add_argument("--phone", default=(os.getenv("LIVE_ALLOWED_NUMBERS", "").split(",")[0].strip() or "919900000001"))
    ap.add_argument("--pdf", default=str(ROOT / "tests/fixtures/reports/diabetes_report.pdf"))
    ap.add_argument("--question", default="Is my sugar normal?")
    a = ap.parse_args()

    tmp = Path(tempfile.mkdtemp(prefix="labbot_dryrun_"))
    os.environ.update({"WHATSAPP_MODE": "dry_run",
                       "SIMULATOR_ENABLED": "true"})
    if not os.getenv("WHATSAPP_APP_SECRET"):
        os.environ["WHATSAPP_APP_SECRET"] = "dry-run-dummy-secret"  # lets the signed simulator path run

    import httpx
    import mongomock

    from app import db
    from app.config import reload_settings, settings
    from app.main import app
    from app.routes.simulator import post_to_webhook
    from app.whatsapp.client import budget_used
    from app.whatsapp.sim_payloads import inbound_message

    reload_settings()
    db.configure(client=mongomock.MongoClient(), name="dry_run_check")  # in-memory: never touches your data
    db.init_db()
    assert settings.whatsapp_mode == "dry_run"

    print("=== Configuration check ===")
    problems = []
    for name, val in [("WHATSAPP_TOKEN", settings.whatsapp_token),
                      ("WHATSAPP_PHONE_NUMBER_ID", settings.whatsapp_phone_number_id),
                      ("WHATSAPP_APP_SECRET (real one)", os.getenv("WHATSAPP_APP_SECRET") != "dry-run-dummy-secret"),
                      ("ANTHROPIC_API_KEY", settings.anthropic_api_key)]:
        ok = bool(val)
        print(f"  {'OK ' if ok else 'MISSING'}  {name}")
        if not ok:
            problems.append(name)
    allowed = a.phone in settings.live_allowed_numbers
    print(f"  {'OK ' if allowed else 'WARN'}  {a.phone[:2]}******{a.phone[-4:]} in LIVE_ALLOWED_NUMBERS")
    print(f"  template={settings.report_ready_template!r} language={settings.template_language!r} "
          f"api={settings.whatsapp_api_version} budget={settings.live_message_budget}")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://dry") as http:
        with open(a.pdf, "rb") as fh:
            r = await http.post("/reports/ingest", headers={"X-API-Key": settings.lab_api_key},
                                data={"phone": a.phone, "patient_name": "Test Patient", "report_id": "DRYRUN-1",
                                      "report_date": "2026-12-10"},
                                files={"pdf_file": (Path(a.pdf).name, fh, "application/pdf")})
        print("\n=== Ingest response ===\n" + r.text)
        code = await post_to_webhook(app, inbound_message(a.phone, a.question))
        print(f"\n(simulated patient reply {a.question!r} -> signed webhook -> HTTP {code})")

    print("\n=== Requests that LIVE mode would send (in order) ===")
    n = 0
    for row in db.col("outbox").find({"status": {"$ne": "superseded"}}).sort("_id", 1):
        n += 1
        print(f"\n--- #{n} {row['kind'].upper()}  (status={row['status']}) ---")
        print(json.dumps(row["payload"], indent=2, ensure_ascii=False))
    print(f"\nLive budget used by this check: {budget_used()} (dry_run never consumes budget)")
    print(f"Message sends in this flow: {n} (template, document, AI answer)")
    if problems:
        print(f"\nFix before going live: {', '.join(problems)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
