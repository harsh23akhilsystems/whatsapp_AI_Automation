"""Set up the multi-report store: tables, the restricted database role, the embedding model and the OCR language file.

    docker compose up -d postgres
    python -m scripts.setup_rag              # safe to run again
    python -m scripts.setup_rag --backfill   # also index the reports already in MongoDB

Needs DATABASE_URL (the bot's role), DATABASE_ADMIN_URL (the owner, used only here) and RAG_HASH_KEY."""
from __future__ import annotations

import os
import sys
import urllib.request

from app.config import BASE_DIR, settings
from app.rag import store
from app.rag.embed import get_embedder

OCR_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/eng.traineddata"


def main() -> int:
    admin = os.environ.get("DATABASE_ADMIN_URL", "")
    if not (admin and settings.database_url and settings.rag_hash_key):
        print("Set DATABASE_URL, DATABASE_ADMIN_URL and RAG_HASH_KEY in .env first (see .env.example).")
        return 1
    store.apply_schema(admin, settings.database_url)
    print("database: ok")
    ocr = BASE_DIR / "data" / "tessdata" / "eng.traineddata"
    if not ocr.exists():
        ocr.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(OCR_URL, ocr)  # noqa: S310 - fixed https URL
    print("OCR language file: ok")
    print(f"embedding model: {settings.embed_model}, {len(get_embedder().query('test'))} dimensions")
    if "--backfill" in sys.argv:
        from app.rag.ingest import index_report, missing_reports
        for rid in missing_reports():
            print(rid, index_report(rid))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
