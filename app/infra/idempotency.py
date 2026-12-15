"""Idempotency + durable inbound events, in the existing `processed_ids` collection.

claim(id, event) inserts {_id: message id, status: queued, event}. A duplicate id (Meta retry) fails the
insert -> skipped. When the turn is done the raw event is removed (only the id stays, for dedupe, until
the retention cleanup). After a crash/restart, events still `queued` are processed again.
"""
from __future__ import annotations

from typing import Protocol

from pymongo.errors import DuplicateKeyError

from app import db


class IdempotencyStore(Protocol):
    def claim(self, message_id: str, event: dict) -> bool: ...
    def done(self, message_id: str) -> None: ...
    def unfinished(self) -> list[dict]: ...


class MongoIdempotencyStore:
    def claim(self, message_id: str, event: dict) -> bool:
        try:
            db.col("processed_ids").insert_one({"_id": message_id, "status": "queued", "event": event,
                                                "created_at": db.utcnow()})
            return True
        except DuplicateKeyError:
            return False

    def done(self, message_id: str) -> None:
        db.col("processed_ids").update_one({"_id": message_id}, {"$set": {"status": "done"}, "$unset": {"event": ""}})

    def unfinished(self) -> list[dict]:
        return [r["event"] for r in db.col("processed_ids").find({"status": "queued", "event": {"$exists": True}})
                .sort("created_at", 1)]
