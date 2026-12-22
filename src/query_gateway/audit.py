"""Audit log (FR-10) and query/conversation log (FR-12), with JSONL file sinks.

The audit log records every tool call and never holds tokens or secrets. The query log follows
the role's logging level and masks sensitive columns. Both are separate stores linked by ids.
PostgreSQL sinks replace the JSONL ones later (FR-12.7); the interface stays the same.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from query_gateway.config import LogLevel

MASK = "***"


@dataclass
class AuditRecord:
    ts: str
    user: str
    groups: list[str]
    service: str
    role: str | None
    chat_id: str
    tool: str
    verdict: str  # ok | rejected | error
    error_code: str | None = None
    sql: str | None = None
    rows: int | None = None
    latency_ms: int | None = None


@dataclass
class QueryLogRecord:
    ts: str
    user: str
    service: str
    role: str
    chat_id: str
    level: str
    tool: str
    verdict: str
    error_code: str | None = None
    attempt: int | None = None
    rows: int | None = None
    sql: str | None = None
    result_sample: dict[str, Any] | None = field(default=None)


class AuditSink(Protocol):
    def write(self, record: AuditRecord) -> None: ...


class QueryLogSink(Protocol):
    def write(self, record: QueryLogRecord) -> None: ...

    def purge_older_than(self, cutoff: datetime) -> int: ...


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class JsonlSink:
    """Append-only JSON Lines file. Thread-safe within one process."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def write(self, record: AuditRecord | QueryLogRecord) -> None:
        line = json.dumps(asdict(record), ensure_ascii=False, default=str)
        with self._lock, open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    def purge_older_than(self, cutoff: datetime) -> int:
        """Drop records whose `ts` is before `cutoff`. Returns the number removed."""
        if not self.path.exists():
            return 0
        with self._lock:
            kept: list[str] = []
            removed = 0
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        ts = datetime.fromisoformat(json.loads(line)["ts"])
                    except (ValueError, KeyError, json.JSONDecodeError):
                        kept.append(line)
                        continue
                    if ts < cutoff:
                        removed += 1
                    else:
                        kept.append(line)
            tmp = self.path.with_suffix(".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(kept)
            os.replace(tmp, self.path)
            return removed


def retention_cutoff(
    retention_days: int, now: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> datetime:
    return now() - timedelta(days=retention_days)


def build_query_log(
    *,
    level: LogLevel,
    base: dict[str, Any],
    sql: str | None,
    columns: Sequence[str] | None = None,
    rows: Sequence[Sequence[Any]] | None = None,
    sensitive_columns: Sequence[str] = (),
    masked_indexes: frozenset[int] | None = frozenset(),
    sample_rows: int = 20,
) -> QueryLogRecord | None:
    """Apply the logging level (FR-12.2). Returns None when nothing may be stored."""
    if level is LogLevel.OFF:
        return None
    record = QueryLogRecord(level=level.value, **base)
    if level in (LogLevel.QUERY, LogLevel.FULL):
        record.sql = sql
    if level is LogLevel.FULL and columns is not None and rows is not None:
        sensitive = {c.lower() for c in sensitive_columns}
        if masked_indexes is None:
            masked_idx = set(range(len(columns)))
        else:
            masked_idx = set(masked_indexes) | {i for i, c in enumerate(columns) if c.lower() in sensitive}
        sample = [[MASK if i in masked_idx else v for i, v in enumerate(r)] for r in rows[:sample_rows]]
        record.result_sample = {"columns": list(columns), "rows": sample}
    return record
