"""Dedicated thread pools so the webhook's tiny database writes never wait behind turn work."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

_webhook_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="webhook")


async def run_webhook_io[T](fn: Callable[..., T], *args: Any) -> T:
    return await asyncio.get_running_loop().run_in_executor(_webhook_pool, fn, *args)
