"""Backend interface. Implementations: fake (tests/demo), txn2 trino-mcp proxy, own executor."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    type: str
    comment: str = ""


@dataclass(frozen=True)
class TableInfo:
    key: str
    columns: list[ColumnInfo]
    partition_columns: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[list[Any]]


class Backend(Protocol):
    """All calls run on behalf of `user` (per-user delegation, D4). Raise BackendError on failure."""

    async def describe_table(self, table_key: str, *, user: str) -> TableInfo: ...

    async def execute(self, sql: str, *, user: str, max_rows: int, timeout_seconds: int) -> QueryResult: ...


class BackendError(Exception):
    """A failure reported by a backend MCP or the database. `message` is mapped by errors_map."""

    def __init__(self, message: str, *, from_db: bool = True) -> None:
        super().__init__(message)
        self.message = message
        self.from_db = from_db
