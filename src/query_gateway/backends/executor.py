"""Own-executor adapter: a thin internal service that holds DB credentials (OQ-6).

Not implemented yet. Likely choice for Oracle (proxy authentication per user, D4).
"""

from __future__ import annotations

from query_gateway.backends.base import QueryResult, TableInfo


class ExecutorBackend:
    def __init__(self, url: str, service_token: str | None) -> None:
        self.url = url
        self._token = service_token

    async def describe_table(self, table_key: str, *, user: str) -> TableInfo:
        raise NotImplementedError("executor backend is not implemented yet")

    async def execute(self, sql: str, *, user: str, max_rows: int, timeout_seconds: int) -> QueryResult:
        raise NotImplementedError("executor backend is not implemented yet")
