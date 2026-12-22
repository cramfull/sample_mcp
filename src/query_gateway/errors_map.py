"""Map backend MCP and database errors to gateway error codes with fix hints (FR-7.2)."""

from __future__ import annotations

import logging
import re

from query_gateway.errors import Code, GatewayError, Source

# (pattern, code, hint). The first match wins. Patterns are matched case-insensitively.
_RULES: tuple[tuple[str, Code, str], ...] = (
    (
        r"filter required on .* for at least one partition column|partition.*filter.*required",
        Code.PARTITION_MISSING,
        "Add a bounded condition on the table's partition column (see describe_table).",
    ),
    (
        r"ORA-01031|ORA-41900|ORA-00942|access denied|permission denied|not authorized",
        Code.DB_PERMISSION_DENIED,
        "The database refused access for this user, or the object does not exist for them. "
        "Tell the user they lack permission; do not retry.",
    ),
    (
        r"exceeded (the )?maximum (execution |run )?time|EXCEEDED_TIME_LIMIT|query.*timed? ?out|"
        r"ORA-01013|ORA-00040",
        Code.QUERY_TIMEOUT,
        "Narrow the partition range or aggregate the data, then try again.",
    ),
    (
        r"exceeded.*scan|max-scan-physical-bytes|ORA-02395|ORA-56720",
        Code.QUERY_TIMEOUT,
        "The query reads too much data. Narrow the range or select fewer columns.",
    ),
    (
        r"syntax error|mismatched input|ORA-00904|ORA-00933|ORA-00936|column .* cannot be resolved|"
        r"line \d+:\d+:",
        Code.DB_SYNTAX_ERROR,
        "Call describe_table again (the table may have changed) and fix the SQL using its column names.",
    ),
)

_MAX_DB_ERROR_LEN = 500
log = logging.getLogger(__name__)


def map_backend_error(message: str, *, from_db: bool = True) -> GatewayError:
    text = message.strip()
    if not from_db:
        # Transport/backend failures can name internal hosts: keep the text in the server log only.
        log.warning("backend failure: %s", _trim(text))
        return GatewayError(
            Code.BACKEND_UNAVAILABLE,
            "the query backend is not reachable",
            hint="Tell the user the data service is temporarily unavailable; do not retry now.",
            source=Source.BACKEND,
        )
    for pattern, code, hint in _RULES:
        if re.search(pattern, text, flags=re.IGNORECASE):
            return GatewayError(
                code,
                "the database rejected the query",
                hint=hint,
                source=Source.DB if from_db else Source.BACKEND,
                db_error=_trim(text),
            )
    return GatewayError(
        Code.DB_ERROR if from_db else Code.BACKEND_UNAVAILABLE,
        "the query failed in the backend",
        hint="Explain the failure to the user; do not retry the same SQL.",
        source=Source.DB if from_db else Source.BACKEND,
        db_error=_trim(text),
    )


def _trim(text: str) -> str:
    # Keep the first line(s) only: enough to fix the SQL, no stack traces.
    first = text.splitlines()[0] if text else ""
    return first[:_MAX_DB_ERROR_LEN]
