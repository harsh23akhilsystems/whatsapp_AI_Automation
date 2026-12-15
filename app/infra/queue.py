"""In-process turn queue: ordered per phone, parallel across phones, bursts merged.

Each phone has a mailbox. The first message starts a mailbox task that waits DEBOUNCE_MS for more
messages from the same person (they become one turn), then runs the turn. Messages arriving while a
turn runs wait for the next turn, so one person's messages are always handled in order. A global
semaphore limits how many turns run at once. Different phones never wait for each other.

Interface-first (`TurnQueue`): a Redis/arq implementation can replace this one for several processes.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger("labbot.queue")


@dataclass
class Inbound:
    phone: str
    message: dict                      # the raw WhatsApp message object
    profile_name: str | None = None
    received_at: float = field(default_factory=time.monotonic)


TurnHandler = Callable[[str, list[Inbound]], Awaitable[None]]


class TurnQueue(Protocol):
    def enqueue(self, item: Inbound) -> None: ...
    async def drain(self, phone: str | None = None) -> None: ...


class InProcessTurnQueue:
    def __init__(self, handler: TurnHandler, *, debounce_ms: int, max_debounce_ms: int,
                 concurrency: int) -> None:
        self._handler = handler
        self._debounce = debounce_ms / 1000
        self._max_debounce = max_debounce_ms / 1000
        self._sem = asyncio.Semaphore(concurrency)
        self._boxes: dict[str, list[Inbound]] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._arrived: dict[str, asyncio.Event] = {}

    def enqueue(self, item: Inbound) -> None:
        self._boxes.setdefault(item.phone, []).append(item)
        self._arrived.setdefault(item.phone, asyncio.Event()).set()
        task = self._tasks.get(item.phone)
        if task is None or task.done():
            self._tasks[item.phone] = asyncio.create_task(self._run(item.phone))

    async def _wait_for_burst(self, phone: str) -> None:
        """Wait until the person has been quiet for the debounce window (capped)."""
        if self._debounce <= 0:
            return
        start = time.monotonic()
        ev = self._arrived[phone]
        while True:
            ev.clear()
            left = self._max_debounce - (time.monotonic() - start)
            try:
                await asyncio.wait_for(ev.wait(), timeout=min(self._debounce, max(left, 0)))
            except TimeoutError:
                return
            if time.monotonic() - start >= self._max_debounce:
                return

    async def _run(self, phone: str) -> None:
        while self._boxes.get(phone):
            await self._wait_for_burst(phone)
            batch, self._boxes[phone] = self._boxes[phone], []
            async with self._sem:
                try:
                    await self._handler(phone, batch)
                except Exception:  # noqa: BLE001 - the handler sends its own fallback; never kill the mailbox
                    log.exception("turn handler crashed")
        self._boxes.pop(phone, None)

    async def drain(self, phone: str | None = None) -> None:
        """Wait until queued turns (for one phone, or all) are finished: tests, simulator, shutdown."""
        while True:
            tasks = [t for p, t in self._tasks.items() if (phone is None or p == phone) and not t.done()]
            if not tasks:
                return
            await asyncio.gather(*tasks, return_exceptions=True)


_queue: InProcessTurnQueue | None = None
_loop_id: int | None = None


def get_queue() -> InProcessTurnQueue:
    """The queue of the running event loop (tests create a new loop per test)."""
    global _queue, _loop_id
    from app.config import settings
    from app.workers.turn_worker import run_turn
    loop_id = id(asyncio.get_running_loop())
    if _queue is None or _loop_id != loop_id:
        _queue = InProcessTurnQueue(run_turn, debounce_ms=settings.debounce_ms,
                                    max_debounce_ms=settings.max_debounce_ms, concurrency=settings.worker_concurrency)
        _loop_id = loop_id
    return _queue
