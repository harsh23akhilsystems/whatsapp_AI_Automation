"""Per-user mailbox: bursts are merged into one turn, order is kept per user, users run in parallel."""
from __future__ import annotations

import asyncio
import time

from app.infra.queue import Inbound, InProcessTurnQueue


def item(phone: str, text: str) -> Inbound:
    return Inbound(phone, {"id": text, "type": "text", "text": {"body": text}}, "x")


async def test_burst_is_one_turn_and_order_is_kept():
    turns: list[tuple[str, list[str]]] = []

    async def handler(phone, batch):
        turns.append((phone, [b.message["id"] for b in batch]))

    q = InProcessTurnQueue(handler, debounce_ms=150, max_debounce_ms=1000, concurrency=8)
    q.enqueue(item("a", "mera cholestrol high h ya low"))
    await asyncio.sleep(0.05)
    q.enqueue(item("a", "non- hdl cholesterol kitna h"))  # 50 ms later: same burst
    await q.drain()
    assert turns == [("a", ["mera cholestrol high h ya low", "non- hdl cholesterol kitna h"])]


async def test_users_run_in_parallel_but_each_user_in_order():
    seen: dict[str, list[str]] = {}

    async def handler(phone, batch):
        await asyncio.sleep(0.2)  # a slow AI answer
        seen.setdefault(phone, []).extend(b.message["id"] for b in batch)

    q = InProcessTurnQueue(handler, debounce_ms=0, max_debounce_ms=0, concurrency=50)
    t = time.monotonic()
    for n in range(3):
        for u in range(20):
            q.enqueue(item(f"u{u}", f"m{n}"))
        await asyncio.sleep(0)
    await q.drain()
    assert all(v == ["m0", "m1", "m2"] for v in seen.values()) and len(seen) == 20
    assert time.monotonic() - t < 1.5  # 20 users x 0.2 s would be 4 s+ if run one after another


async def test_a_crashing_turn_does_not_kill_the_mailbox():
    done: list[str] = []

    async def handler(phone, batch):
        if batch[0].message["id"] == "bad":
            raise RuntimeError("boom")
        done.append(batch[0].message["id"])

    q = InProcessTurnQueue(handler, debounce_ms=0, max_debounce_ms=0, concurrency=4)
    q.enqueue(item("a", "bad"))
    await asyncio.sleep(0.01)
    q.enqueue(item("a", "next"))
    await q.drain()
    assert done == ["next"]
