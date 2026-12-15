"""Circuit breaker: after N failures in a row, fail fast for a cool-down period so replies fall back
to templates built from the report instead of waiting on a provider that is down."""
from __future__ import annotations

import time


class CircuitOpen(RuntimeError):
    pass


class CircuitBreaker:
    def __init__(self, failures: int = 4, cooldown_s: float = 30.0) -> None:
        self.max_failures = failures
        self.cooldown_s = cooldown_s
        self._failures = 0
        self._opened_at: float | None = None

    @property
    def is_open(self) -> bool:
        if self._opened_at is None:
            return False
        if time.monotonic() - self._opened_at >= self.cooldown_s:
            self._opened_at = None  # half-open: let the next call try
            self._failures = self.max_failures - 1
            return False
        return True

    def check(self) -> None:
        if self.is_open:
            raise CircuitOpen("circuit open")

    def success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def failure(self) -> None:
        self._failures += 1
        if self._failures >= self.max_failures:
            self._opened_at = time.monotonic()
