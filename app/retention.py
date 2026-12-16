"""Data retention: delete reports, PDFs and chats older than DATA_RETENTION_DAYS."""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, timedelta

from app import db
from app.config import settings
from app.db import utcnow

log = logging.getLogger("labbot.retention")


def cleanup(days: int | None = None) -> dict:
    days = settings.data_retention_days if days is None else days
    cutoff = utcnow() - timedelta(days=days)
    old = {"created_at": {"$lt": cutoff}}
    counts: dict[str, int] = {}
    counts["reports"] = db.col("reports").delete_many(old).deleted_count  # the PDF is inside the document
    from app.rag import store
    if store.enabled():
        try:
            counts["search_reports"] = store.purge(cutoff.replace(tzinfo=UTC))
        except Exception as e:  # noqa: BLE001 - tried again tomorrow
            log.error("retention cleanup of the Postgres store failed: %s", type(e).__name__)
    for name in ("messages", "outbox", "processed_ids", "handoffs", "ai_usage", "error_log"):
        counts[name] = db.col(name).delete_many(old).deleted_count
    # patients with no reports and no messages left
    n = 0
    for p in list(db.col("patients").find(old, {"_id": 1})):
        if not db.col("reports").find_one({"phone": p["_id"]}, {"_id": 1}) and \
                not db.col("messages").find_one({"phone": p["_id"]}, {"_id": 1}):
            n += db.col("patients").delete_one({"_id": p["_id"]}).deleted_count
    counts["patients"] = n
    if any(counts.values()):
        log.info("retention cleanup (>%d days): %s", days, counts)
    return counts


async def undelivered_loop(every_s: int = 120) -> None:
    """Every 2 min: unanswered inbound messages alert staff; report templates not delivered in time are retried once, then flagged to staff."""
    from app.delivery import check_undelivered
    from app.inbound.guarantee import check_unanswered
    while True:
        await asyncio.sleep(every_s)
        try:
            await check_unanswered()
            from app.safety.critical import escalate_overdue
            await escalate_overdue()
            await check_undelivered()
        except Exception:  # pragma: no cover
            log.exception("undelivered check failed")


async def daily_cleanup_loop() -> None:
    while True:
        await asyncio.sleep(24 * 3600)
        try:
            cleanup()
        except Exception:  # pragma: no cover
            log.exception("retention cleanup failed")
