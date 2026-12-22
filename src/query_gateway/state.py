"""Chat-scoped state: described tables, the retry budget and call rate (FR-7.3, FR-9, FR-10.3).

`ChatStateStore` and `RateLimiter` are interfaces so a shared store (e.g. Redis) can replace the in-memory one
when the gateway runs with more than one replica (NFR-3).
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Protocol


class ChatStateStore(Protocol):
    def mark_described(self, user: str, chat_id: str, table_key: str, ttl_seconds: int) -> None: ...

    def undescribed(self, user: str, chat_id: str, table_keys: list[str]) -> list[str]: ...

    def failures(self, user: str, chat_id: str) -> int: ...

    def record_failure(self, user: str, chat_id: str, ttl_seconds: int) -> int: ...

    def reset_failures(self, user: str, chat_id: str) -> None: ...


class InMemoryChatStateStore:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._described: dict[tuple[str, str, str], float] = {}
        self._failures: dict[tuple[str, str], tuple[int, float]] = {}
        self._writes = 0

    _PURGE_EVERY = 1000  # writes between sweeps of expired entries

    def mark_described(self, user: str, chat_id: str, table_key: str, ttl_seconds: int) -> None:
        with self._lock:
            self._described[(user, chat_id, table_key)] = self._clock() + ttl_seconds
            self._maybe_purge()

    def undescribed(self, user: str, chat_id: str, table_keys: list[str]) -> list[str]:
        now = self._clock()
        with self._lock:
            return [k for k in table_keys if self._described.get((user, chat_id, k), 0.0) <= now]

    def failures(self, user: str, chat_id: str) -> int:
        with self._lock:
            count, expires = self._failures.get((user, chat_id), (0, 0.0))
            return count if expires > self._clock() else 0

    def record_failure(self, user: str, chat_id: str, ttl_seconds: int) -> int:
        now = self._clock()
        with self._lock:
            count, expires = self._failures.get((user, chat_id), (0, 0.0))
            count = (count if expires > now else 0) + 1
            self._failures[(user, chat_id)] = (count, now + ttl_seconds)
            self._maybe_purge()
            return count

    def reset_failures(self, user: str, chat_id: str) -> None:
        with self._lock:
            self._failures.pop((user, chat_id), None)

    def _maybe_purge(self) -> None:
        """Drop expired entries now and then, so rotating chat ids cannot grow memory forever."""
        self._writes += 1
        if self._writes % self._PURGE_EVERY:
            return
        now = self._clock()
        self._described = {k: v for k, v in self._described.items() if v > now}
        self._failures = {k: v for k, v in self._failures.items() if v[1] > now}


class RateLimiter(Protocol):
    def hit(self, key: tuple[str, ...], limit: int, window_seconds: float) -> float | None:
        """Record one call. Return None if allowed, else the seconds until a call is allowed again."""
        ...


class InMemoryRateLimiter:
    """Sliding-window limiter (FR-10.3). A rejected call is not recorded, so it does not extend the wait."""

    _PURGE_EVERY = 1000

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[tuple[str, ...], deque[float]] = {}
        self._calls = 0

    def hit(self, key: tuple[str, ...], limit: int, window_seconds: float) -> float | None:
        now = self._clock()
        with self._lock:
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - window_seconds:
                hits.popleft()
            if len(hits) >= limit:
                return max(hits[0] + window_seconds - now, 0.0)
            hits.append(now)
            self._calls += 1
            if self._calls % self._PURGE_EVERY == 0:
                self._hits = {k: v for k, v in self._hits.items() if v and v[-1] > now - window_seconds}
            return None
