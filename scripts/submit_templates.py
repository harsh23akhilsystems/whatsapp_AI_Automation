"""Submit templates/report_ready_v1.json to Meta (Message Template API).

  python -m scripts.submit_templates             # dry run: prints exactly what would be sent (default)
  python -m scripts.submit_templates --submit    # really submits (needs WHATSAPP_TOKEN, WHATSAPP_BUSINESS_ACCOUNT_ID,
                                                 #  WHATSAPP_APP_ID in .env, and a confirmation prompt)

Steps (live): 1) upload templates/sample_report.pdf with the Resumable Upload API to get a header_handle,
2) POST each template to /{WABA_ID}/message_templates. Meta then reviews it (minutes to 24 h).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

import httpx

from app.config import settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = ROOT / "templates" / "report_ready_v1.json"
SAMPLE = ROOT / "templates" / "sample_report.pdf"
GRAPH = "https://graph.facebook.com/v21.0"


def bodies(handle: str) -> list[dict]:
    out = []
    for t in json.loads(SPEC.read_text())["templates"]:
        t = json.loads(json.dumps(t).replace("<FILLED_BY_SCRIPT>", handle))
        out.append(t)
    return out


def upload_sample(token: str, app_id: str) -> str:
    data = SAMPLE.read_bytes()
    s = httpx.post(f"{GRAPH}/{app_id}/uploads", params={"file_length": len(data), "file_type": "application/pdf",
                                                       "file_name": SAMPLE.name}, headers={"Authorization": f"OAuth {token}"})
    s.raise_for_status()
    up = httpx.post(f"{GRAPH}/{s.json()['id']}", content=data,
                    headers={"Authorization": f"OAuth {token}", "file_offset": "0"})
    up.raise_for_status()
    return up.json()["h"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--submit", action="store_true", help="really call Meta (asks for confirmation)")
    a = ap.parse_args()
    waba, app_id, token = settings.whatsapp_business_account_id, settings.whatsapp_app_id, settings.whatsapp_token
    if not a.submit:
        for b in bodies("<header_handle from the sample PDF upload>"):
            print(f"POST {GRAPH}/{waba or '<WHATSAPP_BUSINESS_ACCOUNT_ID>'}/message_templates")
            print(json.dumps(b, ensure_ascii=False, indent=2))
        print("\nDry run only. Use --submit to send to Meta.")
        return 0
    if not (waba and app_id and token):
        print("Set WHATSAPP_BUSINESS_ACCOUNT_ID, WHATSAPP_APP_ID and WHATSAPP_TOKEN in .env first.")
        return 2
    if input("This submits 2 templates to Meta for review. Type SUBMIT to continue: ").strip() != "SUBMIT":
        print("Cancelled.")
        return 1
    handle = upload_sample(token, app_id)
    for b in bodies(handle):
        r = httpx.post(f"{GRAPH}/{waba}/message_templates", json=b, headers={"Authorization": f"Bearer {token}"})
        print(b["language"], r.status_code, r.text[:300])
    return 0


if __name__ == "__main__":
    sys.exit(main())
