"""Backends execute guard-approved SQL. Choose per engine after the P0 spike (OQ-6)."""

from query_gateway.backends.base import Backend, ColumnInfo, QueryResult, TableInfo
from query_gateway.backends.factory import build_backend

__all__ = ["Backend", "ColumnInfo", "QueryResult", "TableInfo", "build_backend"]
