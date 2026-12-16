"""FastAPI application entrypoint:  uvicorn app.main:app --reload"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import db
from app.config import settings
from app.reports import pipeline
from app.retention import cleanup, daily_cleanup_loop, undelivered_loop
from app.routes import admin, console, ingest, links, simulator, staff, webhook
from app.utils import mask_phone, setup_logging

log = logging.getLogger("labbot")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(settings.log_level)
    db.get_db()  # connects unless tests already configured an in-memory client
    try:
        db.init_db()
    except Exception as e:
        raise RuntimeError(f"Cannot reach MongoDB at MONGODB_URI (db '{settings.mongodb_db}'): "
                           f"{type(e).__name__}. Is MongoDB running?") from e
    cleanup()
    task = asyncio.create_task(daily_cleanup_loop())
    watch = asyncio.create_task(undelivered_loop())
    from app.conversation import requeue_unfinished
    requeued = requeue_unfinished()  # messages received but not answered before a restart
    if requeued:
        log.info("answering %d message(s) left unanswered by the last shutdown", requeued)
    resumed = pipeline.resume_unfinished()  # reports left half-read by a restart
    if resumed:
        log.info("re-reading %d report(s) left unfinished by the last shutdown", resumed)
    from app.rag import ingest as rag_ingest
    from app.rag import store as rag_store
    indexing = asyncio.create_task(rag_ingest.start()) if rag_store.enabled() else None
    log.info("WHATSAPP_MODE=%s | Claude model=%s (key %s) | MongoDB db=%s | live allowed=%s",
             settings.whatsapp_mode, settings.llm_model, "set" if settings.llm_enabled else "MISSING",
             settings.mongodb_db, [mask_phone(n) for n in settings.live_allowed_numbers])
    if not settings.report_template_document:
        log.warning("REPORT_READY_TEMPLATE=%s has no PDF header: the PDF waits until the patient writes. Submit "
                    "templates/report_ready_v1.json (docs/template_submission.md), then set "
                    "REPORT_READY_TEMPLATE=report_ready_v1 and TEMPLATE_LANGUAGE=en.", settings.report_ready_template)
    from app.safety.signoff import problems as signoff_problems
    for p in signoff_problems():
        log.warning("CLINICAL SIGN-OFF MISSING: %s (docs/critical_values_for_pathologist.md)", p)
    if not settings.report_fallback_template:
        log.warning("REPORT_FALLBACK_TEMPLATE is not set: if the report template is paused or rejected, staff are "
                    "alerted but no fallback message is sent.")
    if settings.whatsapp_mode == "live":
        log.warning("LIVE MODE: real WhatsApp messages will be sent (budget %d)", settings.live_message_budget)
    yield
    task.cancel()
    watch.cancel()
    if indexing:
        indexing.cancel()
    from app.infra.http import close_all
    from app.infra.queue import get_queue
    try:
        await asyncio.wait_for(get_queue().drain(), timeout=10)  # finish turns in progress
    except TimeoutError:
        log.warning("shutdown: some turns unfinished; they are re-queued at the next start")
    await close_all()
    rag_store.close()
    for t in list(pipeline._TASKS):  # unfinished ones stay "processing" and resume on next start
        t.cancel()


app = FastAPI(title="WhatsApp AI Lab-Report Assistant", version="1.0.0", lifespan=lifespan)
app.include_router(ingest.router, tags=["ingest"])
app.include_router(webhook.router, tags=["webhook"])
app.include_router(admin.router, tags=["admin"])
app.include_router(simulator.router, tags=["simulator"])
app.include_router(console.router, tags=["console"])
app.include_router(links.router, tags=["links"])
app.include_router(staff.router, tags=["staff"])


@app.get("/health")
def health():
    return {"status": "ok", "mode": settings.whatsapp_mode}
