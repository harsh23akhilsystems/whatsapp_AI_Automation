"""Push every PDF in a folder to /reports/ingest (for testing with real sample reports).

    python scripts/ingest_folder.py ./my_pdfs --phone 919900000001
    python scripts/ingest_folder.py ./my_pdfs --phone-map phones.csv   # csv: filename,phone[,patient_name,report_date]

Uses LAB_API_KEY from .env. Talks to a running server (default http://localhost:8001).
Note: each ingest triggers a delivery. Keep WHATSAPP_MODE=mock unless you mean it.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv


def main() -> int:
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--phone", help="send all PDFs to this phone (E.164 without +)")
    ap.add_argument("--phone-map", help="CSV filename,phone[,patient_name,report_date]")
    ap.add_argument("--url", default="http://localhost:8001")
    a = ap.parse_args()

    mapping: dict[str, dict] = {}
    if a.phone_map:
        with open(a.phone_map, newline="") as fh:
            for row in csv.reader(fh):
                if row and not row[0].startswith("#"):
                    mapping[row[0]] = {"phone": row[1], "patient_name": row[2] if len(row) > 2 else "",
                                       "report_date": row[3] if len(row) > 3 else ""}
    pdfs = sorted(Path(a.folder).glob("*.pdf"))
    if not pdfs:
        print("no PDFs found")
        return 1
    key = os.getenv("LAB_API_KEY", "change-me")
    with httpx.Client(base_url=a.url, timeout=180) as c:
        mode = c.get("/health").json().get("mode")
        print(f"server mode: {mode}")
        if mode == "live":
            print("Server is in LIVE mode: every ingest sends real WhatsApp messages. Aborting; "
                  "switch to mock/dry_run for bulk ingests.")
            return 2
        for pdf in pdfs:
            info = mapping.get(pdf.name, {})
            phone = info.get("phone") or a.phone
            if not phone:
                print(f"skip {pdf.name}: no phone")
                continue
            data = {"phone": phone, "report_id": pdf.stem}
            data.update({k: v for k, v in info.items() if v and k != "phone"})
            with pdf.open("rb") as fh:
                r = c.post("/reports/ingest", headers={"X-API-Key": key}, data=data,
                           files={"pdf_file": (pdf.name, fh, "application/pdf")})
            print(f"{pdf.name}: {r.status_code} {r.text[:200]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
