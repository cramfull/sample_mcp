"""In-memory backend for unit tests and local demos. It does not evaluate SQL."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from query_gateway.backends.base import BackendError, ColumnInfo, QueryResult, TableInfo


class FakeBackend:
    def __init__(
        self,
        tables: dict[str, TableInfo] | None = None,
        rows: dict[str, list[list[Any]]] | None = None,
        *,
        on_execute: Callable[[str, str], QueryResult | None] | None = None,
    ) -> None:
        self.tables = {k.lower(): v for k, v in (tables or {}).items()}
        self.rows = {k.lower(): v for k, v in (rows or {}).items()}
        self.on_execute = on_execute
        self.calls: list[tuple[str, str]] = []  # (kind, payload) for assertions
        self.fail_next: str | None = None

    async def describe_table(self, table_key: str, *, user: str) -> TableInfo:
        self.calls.append(("describe", table_key))
        info = self.tables.get(table_key.lower())
        if info is None:
            raise BackendError(f"Table '{table_key}' does not exist")
        return info

    async def execute(self, sql: str, *, user: str, max_rows: int, timeout_seconds: int) -> QueryResult:
        self.calls.append(("execute", sql))
        if self.fail_next is not None:
            message, self.fail_next = self.fail_next, None
            raise BackendError(message)
        if self.on_execute is not None:
            custom = self.on_execute(sql, user)
            if custom is not None:
                return custom
        lowered = sql.lower()
        for key, info in self.tables.items():
            if key in lowered or key.split(".")[-1] in lowered:
                data = self.rows.get(key, [])
                return QueryResult(columns=[c.name for c in info.columns], rows=data[:max_rows])
        return QueryResult(columns=[], rows=[])

    @classmethod
    def from_config(cls, data: dict[str, Any]) -> FakeBackend:
        tables: dict[str, TableInfo] = {}
        rows: dict[str, list[list[Any]]] = {}
        for key, spec in (data.get("tables") or {}).items():
            cols = [
                ColumnInfo(c["name"], c.get("type", "varchar"), c.get("comment", "")) for c in spec["columns"]
            ]
            tables[key] = TableInfo(
                key=key.lower(), columns=cols, partition_columns=spec.get("partition_columns", [])
            )
            rows[key] = spec.get("rows", [])
        return cls(tables, rows)
