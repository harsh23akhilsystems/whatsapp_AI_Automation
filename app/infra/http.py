"""One shared, pooled httpx.AsyncClient per event loop (reused connections to graph.facebook.com)."""
from __future__ import annotations

import asyncio

import httpx

_clients: dict[tuple[int, int], httpx.AsyncClient] = {}


def shared_client(transport: httpx.AsyncBaseTransport | None = None, timeout: float = 15.0) -> httpx.AsyncClient:
    key = (id(asyncio.get_running_loop()), id(transport))
    c = _clients.get(key)
    if c is None or c.is_closed:
        c = httpx.AsyncClient(transport=transport, timeout=httpx.Timeout(timeout, connect=5.0),
                              limits=httpx.Limits(max_connections=50, max_keepalive_connections=20))
        _clients[key] = c
    return c


async def close_all() -> None:
    for c in list(_clients.values()):
        await c.aclose()
    _clients.clear()
