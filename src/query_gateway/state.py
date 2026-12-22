"""Chat-scoped state: described tables and the retry budget (FR-7.3, FR-9.2, FR-9.4).

`ChatStateStore` is an interface so a shared store (e.g. Redis) can replace the in-memory one
when the gateway runs with more than one replica (NFR-3).
"""

from __future__ import annotations

import threading
import time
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
