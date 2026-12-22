"""Proxy adapter: the gateway calls txn2/mcp-trino as an MCP client (D5).

Not implemented yet. The P0 spike must first confirm that txn2/mcp-trino can run each query
as the calling user (impersonation). Without that, per-user permissions (D4) cannot be met and
this adapter must not be used for production data.
"""

from __future__ import annotations

from query_gateway.backends.base import QueryResult, TableInfo


class TrinoMcpBackend:
    def __init__(self, url: str, service_token: str | None) -> None:
        self.url = url
        self._token = service_token

    async def describe_table(self, table_key: str, *, user: str) -> TableInfo:
        raise NotImplementedError("trino_mcp backend is pending the P0 impersonation check")

    async def execute(self, sql: str, *, user: str, max_rows: int, timeout_seconds: int) -> QueryResult:
        raise NotImplementedError("trino_mcp backend is pending the P0 impersonation check")
