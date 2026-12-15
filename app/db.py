"""MongoDB storage (pymongo). Everything the bot keeps lives in these 10 collections:

patients       {_id: phone, name, last_inbound_at, created_at}
reports        {_id: int, report_id (unique), phone, patient_name, report_date, test_names, raw_text,
                structured: {tests, summary}, parse_status, pdf (binary, the report PDF), pdf_size,
                doctor_name, doctor_phone, hospital_name, hospital_address (optional: the patient's assigned
                doctor, see app/contacts/doctor_contact.py; else DOCTOR_* / HOSPITAL_* from .env),
                created_at}
messages       {_id: int, phone, direction: in|out, msg_type, text, wa_message_id, meta, created_at}
outbox         {_id: int, phone, kind: template|document|text, mode, status, payload, text,
                pdf_report_id (whose PDF a document carries), report_id, wa_message_id, error, created_at, updated_at}
handoffs       {_id: int, phone, reason, resolved, created_at}
ai_usage       {_id: int, phone, purpose, model, prompt_tokens, completion_tokens, created_at}
error_log      {_id: int, source, message, created_at}
processed_ids  {_id: inbound WhatsApp message id, created_at}          (idempotency)
audit_log      {_id: int, action, phone, report_id, actor, details, created_at}   (DPDP access/consent/
               critical-alert/delivery/deletion trail; no report values or message text)
counters       {_id: collection name, seq}                             (auto-increment ids)
               {_id: "live_budget", used, updated_at}                  (persistent live-send counter)

Integer ids keep insertion order (chat history, outbox) and short ids in URLs (/console/media/{id}).
All datetimes are naive UTC. PDFs are stored inside the report document (max 15 MB, below
MongoDB's 16 MB document limit); read them with `load_pdf`, and leave `pdf` out of other queries.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pymongo import ASCENDING, DESCENDING, MongoClient, ReturnDocument
from pymongo.collection import Collection
from pymongo.database import Database
from pymongo.errors import DuplicateKeyError

from app.config import settings

BUDGET_ID = "live_budget"  # document in `counters` holding the live-send budget
NO_PDF = {"pdf": 0}        # projection: leave the PDF bytes out of report queries

_client: Any = None
_db: Database | None = None


def utcnow() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def configure(uri: str | None = None, name: str | None = None, client: Any = None) -> None:
    """(Re)connect. `client` lets tests and the offline harness pass an in-memory mongomock client."""
    global _client, _db
    if _client is not None and _client is not client:
        try:
            _client.close()
        except Exception:  # noqa: BLE001
            pass
    _client = client if client is not None else MongoClient(
        uri or settings.mongodb_uri, serverSelectionTimeoutMS=settings.mongodb_timeout_ms,
        appname="whatsapp-ai-bot")
    _db = _client[name or settings.mongodb_db]


def get_db() -> Database:
    if _db is None:
        configure()
    assert _db is not None
    return _db


def col(name: str) -> Collection:
    return get_db()[name]


def next_id(name: str) -> int:
    doc = col("counters").find_one_and_update({"_id": name}, {"$inc": {"seq": 1}}, upsert=True,
                                              return_document=ReturnDocument.AFTER)
    assert doc is not None  # upsert=True always returns the document
    return int(doc["seq"])


def insert(name: str, doc: dict) -> int:
    """Insert with an auto-increment integer _id and created_at (unless given). Returns the id.

    If the counter ever falls behind the collection (e.g. data copied or renamed by hand), it is moved
    past the highest existing id and the insert is retried instead of failing."""
    for _ in range(3):
        row = {"created_at": utcnow(), **doc, "_id": next_id(name)}
        try:
            col(name).insert_one(row)
            return row["_id"]
        except DuplicateKeyError:
            if col(name).find_one({"_id": row["_id"]}, {"_id": 1}) is None:
                raise  # a real duplicate (e.g. same report_id), not a counter problem
            top = col(name).find_one({}, {"_id": 1}, sort=[("_id", -1)])
            col("counters").update_one({"_id": name}, {"$max": {"seq": int(top["_id"]) if top else 0}}, upsert=True)
    raise RuntimeError(f"could not allocate an id in {name}")


def init_db() -> None:
    """Create indexes and the budget row. Safe to call on every start."""
    col("reports").create_index("report_id", unique=True)
    col("reports").create_index([("phone", ASCENDING), ("created_at", DESCENDING)])
    col("reports").create_index("created_at")
    col("messages").create_index([("phone", ASCENDING), ("_id", DESCENDING)])
    col("messages").create_index("created_at")
    col("outbox").create_index([("phone", ASCENDING), ("_id", ASCENDING)])
    col("outbox").create_index("wa_message_id")
    col("outbox").create_index("status")
    col("outbox").create_index("created_at")
    col("handoffs").create_index([("phone", ASCENDING), ("resolved", ASCENDING)])
    col("audit_log").create_index([("phone", ASCENDING), ("_id", DESCENDING)])
    col("audit_log").create_index("action")
    for name in ("patients", "processed_ids", "ai_usage", "error_log", "handoffs", "audit_log"):
        col(name).create_index("created_at")
    col("counters").update_one({"_id": BUDGET_ID}, {"$setOnInsert": {"used": 0, "updated_at": utcnow()}}, upsert=True)


def load_pdf(report_id: str | None) -> bytes | None:
    """The stored PDF of a report, or None."""
    if not report_id:
        return None
    r = col("reports").find_one({"report_id": report_id}, {"pdf": 1})
    if not r or not r.get("pdf"):
        return None
    from app.privacy.crypto import unseal
    return unseal(bytes(r["pdf"]))


def ping() -> bool:
    try:
        get_db().command("ping")
        return True
    except Exception:  # noqa: BLE001
        return False
