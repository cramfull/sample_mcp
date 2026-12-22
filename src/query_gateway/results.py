"""Result shaping: row caps, CSV output, and signed pagination cursors (FR-5)."""

from __future__ import annotations

import base64
import csv
import hashlib
import hmac
import io
import json
import secrets
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from query_gateway.errors import Code, GatewayError


@dataclass(frozen=True)
class StoredResult:
    columns: list[str]
    rows: list[list[Any]]
    total: int
    truncated: bool  # more rows existed than the row cap allowed


def to_csv(columns: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
    return buf.getvalue()


class CursorCodec:
    """Opaque, signed, expiring cursors bound to the user, the chat and the stored result."""

    def __init__(self, secret: bytes, clock: Callable[[], float] = time.time) -> None:
        if len(secret) < 32:
            raise ValueError("cursor secret must be at least 32 bytes")
        self._secret = secret
        self._clock = clock

    def _binding(self, user: str, chat_id: str, service: str, role: str) -> str:
        # Keyed hash: binds the cursor without putting the user id in the (readable) payload.
        material = json.dumps([user, chat_id, service, role]).encode()
        return hmac.new(self._secret, b"bind:" + material, hashlib.sha256).hexdigest()[:32]

    def encode(
        self, *, qid: str, offset: int, user: str, chat_id: str, service: str, role: str, ttl_seconds: int
    ) -> str:
        payload = {
            "q": qid,
            "o": offset,
            "b": self._binding(user, chat_id, service, role),
            "e": int(self._clock()) + ttl_seconds,
        }
        body = (
            base64.urlsafe_b64encode(json.dumps(payload, separators=(",", ":")).encode()).decode().rstrip("=")
        )
        sig = hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()[:32]
        return f"{body}.{sig}"

    def decode(self, cursor: str, *, user: str, chat_id: str, service: str, role: str) -> tuple[str, int]:
        invalid = GatewayError(
            Code.CURSOR_INVALID,
            "the page cursor is invalid or expired",
            hint="Run the query again with run_query to get a new cursor.",
        )
        try:
            body, sig = cursor.rsplit(".", 1)
            expected = hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()[:32]
            if not hmac.compare_digest(sig, expected):
                raise invalid
            payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
            bound = hmac.compare_digest(str(payload["b"]), self._binding(user, chat_id, service, role))
            if not bound or int(payload["e"]) < self._clock():
                raise invalid
            return str(payload["q"]), int(payload["o"])
        except GatewayError:
            raise
        except Exception:
            raise invalid from None


class ResultCache:
    """In-memory store of executed results for pagination. Single-replica only (see design.md)."""

    def __init__(
        self, ttl_seconds: int, max_entries: int = 500, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl_seconds
        self._max = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        self._items: dict[str, tuple[float, StoredResult]] = {}

    def put(self, result: StoredResult) -> str:
        qid = secrets.token_urlsafe(16)
        now = self._clock()
        with self._lock:
            self._evict(now)
            if len(self._items) >= self._max:
                oldest = min(self._items, key=lambda k: self._items[k][0])
                self._items.pop(oldest)
            self._items[qid] = (now + self._ttl, result)
        return qid

    def get(self, qid: str) -> StoredResult | None:
        now = self._clock()
        with self._lock:
            item = self._items.get(qid)
            if item is None or item[0] <= now:
                self._items.pop(qid, None)
                return None
            return item[1]

    def _evict(self, now: float) -> None:
        for k in [k for k, (exp, _) in self._items.items() if exp <= now]:
            self._items.pop(k)
