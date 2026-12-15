"""Per-turn trace: a correlation id and the duration of each stage, logged as one JSON line.

No phone numbers or message text are logged: only the masked phone and stage timings.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

log = logging.getLogger("labbot.trace")


@dataclass
class Trace:
    phone_masked: str
    enqueued_at: float                      # time.monotonic() when the first message of the turn arrived
    trace_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    stages: dict[str, float] = field(default_factory=dict)
    reply_ms: list[float] = field(default_factory=list)   # per answered message group: arrival -> reply sent
    started_at: float = field(default_factory=time.monotonic)

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        t0 = time.monotonic()
        try:
            yield
        finally:
            self.stages[name] = round((time.monotonic() - t0) * 1000, 1)

    def finish(self, **extra: object) -> dict:
        now = time.monotonic()
        data = {"trace_id": self.trace_id, "phone": self.phone_masked,
                "queue_wait_ms": round((self.started_at - self.enqueued_at) * 1000, 1),
                "total_ms": round((now - self.enqueued_at) * 1000, 1), **{f"{k}_ms": v for k, v in self.stages.items()},
                "reply_ms": self.reply_ms,
                **extra}
        log.info("turn %s", json.dumps(data, ensure_ascii=False))
        return data
