"""Error contract shared by every tool (FR-7.1).

Every failure the agent can see is a GatewayError serialized to a fixed shape, so the
agent can decide whether and how to retry. Never put stack traces or secrets in it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class Source(StrEnum):
    GATEWAY = "gateway"
    BACKEND = "backend"
    DB = "db"


class Code(StrEnum):
    # access
    UNAUTHENTICATED = "GW_UNAUTHENTICATED"
    FORBIDDEN_SERVICE = "GW_FORBIDDEN_SERVICE"
    OPERATION_DENIED = "GW_OPERATION_DENIED"
    TABLE_NOT_ALLOWED = "GW_TABLE_NOT_ALLOWED"
    # guard
    SQL_PARSE_ERROR = "GW_SQL_PARSE_ERROR"
    MULTI_STATEMENT = "GW_MULTI_STATEMENT"
    STATEMENT_FORBIDDEN = "GW_STATEMENT_FORBIDDEN"
    PARTITION_MISSING = "GW_PARTITION_MISSING"
    PARTITION_UNBOUNDED = "GW_PARTITION_UNBOUNDED"
    PARTITION_RANGE_TOO_WIDE = "GW_PARTITION_RANGE_TOO_WIDE"
    SELECT_STAR = "GW_SELECT_STAR"
    # flow
    CONTEXT_REQUIRED = "GW_CONTEXT_REQUIRED"
    RETRY_EXHAUSTED = "GW_RETRY_EXHAUSTED"
    CURSOR_INVALID = "GW_CURSOR_INVALID"
    RATE_LIMITED = "GW_RATE_LIMITED"
    # backend / db
    BACKEND_UNAVAILABLE = "GW_BACKEND_UNAVAILABLE"
    BACKEND_BUSY = "GW_BACKEND_BUSY"
    QUERY_TIMEOUT = "GW_QUERY_TIMEOUT"
    DB_PERMISSION_DENIED = "GW_DB_PERMISSION_DENIED"
    DB_SYNTAX_ERROR = "GW_DB_SYNTAX_ERROR"
    DB_ERROR = "GW_DB_ERROR"
    INTERNAL = "GW_INTERNAL"


# Default retryability per code. Permission problems are never retryable: the agent must
# explain them instead of trying to work around them (FR-7.4).
_RETRYABLE: dict[Code, bool] = {
    Code.UNAUTHENTICATED: False,
    Code.FORBIDDEN_SERVICE: False,
    Code.OPERATION_DENIED: False,
    Code.TABLE_NOT_ALLOWED: False,
    Code.SQL_PARSE_ERROR: True,
    Code.MULTI_STATEMENT: True,
    Code.STATEMENT_FORBIDDEN: False,
    Code.PARTITION_MISSING: True,
    Code.PARTITION_UNBOUNDED: True,
    Code.PARTITION_RANGE_TOO_WIDE: True,
    Code.SELECT_STAR: True,
    Code.CONTEXT_REQUIRED: True,
    Code.RETRY_EXHAUSTED: False,
    Code.CURSOR_INVALID: False,
    Code.RATE_LIMITED: False,  # retrying at once only adds load; tell the user to wait
    Code.BACKEND_UNAVAILABLE: False,
    Code.BACKEND_BUSY: False,  # not the query's fault; must not spend the retry budget
    Code.QUERY_TIMEOUT: True,
    Code.DB_PERMISSION_DENIED: False,
    Code.DB_SYNTAX_ERROR: True,
    Code.DB_ERROR: False,
    Code.INTERNAL: False,
}

# Error codes that count against the per-chat retry budget (query-fix loop failures).
# CONTEXT_REQUIRED is a flow correction (call describe_table first), not a failed query.
COUNTS_AGAINST_BUDGET: frozenset[Code] = frozenset(
    c for c, r in _RETRYABLE.items() if r and c is not Code.CONTEXT_REQUIRED
)


@dataclass
class GatewayError(Exception):
    code: Code
    message: str
    hint: str = ""
    source: Source = Source.GATEWAY
    db_error: str | None = None
    retryable: bool | None = None
    attempt: int | None = None
    max_attempts: int | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.retryable is None:
            self.retryable = _RETRYABLE.get(self.code, False)
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "ok": False,
            "error_code": self.code.value,
            "source": self.source.value,
            "message": self.message,
            "hint": self.hint,
            "retryable": self.retryable,
            "attempt": self.attempt,
            "max_attempts": self.max_attempts,
        }
        if self.db_error is not None:
            out["db_error"] = self.db_error
        if self.details:
            out["details"] = self.details
        return out

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)
