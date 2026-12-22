"""Gateway configuration: services, roles, tables, limits, auth and logging (FR-2, FR-5, FR-12).

Secrets are never stored here. Fields ending in `_env` name the environment variable that holds them.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class Operation(StrEnum):
    SELECT = "SELECT"
    INSERT = "INSERT"
    UPDATE = "UPDATE"
    DELETE = "DELETE"
    MERGE = "MERGE"
    DDL = "DDL"


class LogLevel(StrEnum):
    OFF = "off"
    METADATA = "metadata"
    QUERY = "query"
    FULL = "full"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Limits(_Strict):
    max_rows: int = Field(1000, ge=1)
    page_size: int = Field(100, ge=1)
    max_partition_days: int = Field(31, ge=1)
    max_attempts: int = Field(3, ge=1)
    context_ttl_seconds: int = Field(1800, ge=1)
    metadata_ttl_seconds: int = Field(300, ge=0)
    query_timeout_seconds: int = Field(60, ge=1)
    cursor_ttl_seconds: int = Field(1800, ge=1)
    max_page_bytes: int = Field(65536, ge=1024)  # CSV size cap of one page (FR-5.1)
    max_failures_per_hour: int = Field(30, ge=1)  # per user, across chats (chat ids come from a header)
    max_calls_per_minute: int = Field(120, ge=1)  # per user and service, all tools (FR-10.3)
    queue_timeout_seconds: float = Field(10, ge=0)  # wait for a free backend slot (FR-6.4)
    # The gateway stops waiting this long after query_timeout_seconds, so the backend's own
    # timeout (which can cancel the DB query) fires first.
    timeout_grace_seconds: float = Field(5, ge=0)


class LimitsOverride(_Strict):
    max_rows: int | None = Field(None, ge=1)
    page_size: int | None = Field(None, ge=1)
    max_partition_days: int | None = Field(None, ge=1)
    max_attempts: int | None = Field(None, ge=1)

    def apply(self, base: Limits) -> Limits:
        return base.model_copy(update={k: v for k, v in self.model_dump().items() if v is not None})


class TableConfig(_Strict):
    name: str  # fully qualified: catalog.schema.table (Trino) or schema.table (Oracle)
    description: str = ""
    partition_column: str | None = None
    partition_type: Literal["date", "string", "number"] = "date"
    max_partition_days: int | None = Field(None, ge=1)
    allow_select_star: bool = False
    sensitive_columns: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return self.name.lower()


class RoleConfig(_Strict):
    name: str
    groups: tuple[str, ...]
    operations: tuple[Operation, ...] = (Operation.SELECT,)
    tables: tuple[str, ...] = ("*",)  # registered table names, or "*" for all registered tables
    scope: str | None = None  # human/LLM-readable description of a restricted data scope (FR-2.5)
    log_level: LogLevel = LogLevel.QUERY
    limits: LimitsOverride = LimitsOverride()

    def allows_table(self, table_key: str) -> bool:
        return "*" in self.tables or table_key in {t.lower() for t in self.tables}


class BackendConfig(_Strict):
    type: Literal["fake", "trino_mcp", "executor"] = "fake"
    url: str | None = None
    token_env: str | None = None
    fake_data: dict[str, Any] = Field(default_factory=dict)


class ServiceConfig(_Strict):
    name: str
    engine: Literal["trino", "oracle"]
    timezone: str = "Asia/Seoul"
    default_catalog: str | None = None
    default_schema: str | None = None
    backend: BackendConfig = BackendConfig()
    max_concurrent_queries: int = Field(5, ge=1)  # backend queries in flight per replica (FR-6.4)
    tables: tuple[TableConfig, ...] = ()
    roles: tuple[RoleConfig, ...] = ()

    @property
    def dialect(self) -> str:
        return self.engine

    def table(self, key: str) -> TableConfig | None:
        for t in self.tables:
            if t.key == key.lower():
                return t
        return None

    @model_validator(mode="after")
    def _check_role_tables(self) -> ServiceConfig:
        known = {t.key for t in self.tables}
        for role in self.roles:
            unknown = [t for t in role.tables if t != "*" and t.lower() not in known]
            if unknown:
                raise ValueError(
                    f"role {role.name!r} in service {self.name!r} lists unregistered tables {unknown}"
                )
        return self


_ASYMMETRIC_ALG_PREFIXES = ("RS", "PS", "ES", "EDDSA")


class AuthConfig(_Strict):
    mode: Literal["jwks", "static"] = "jwks"
    issuer: str
    audience: str
    jwks_url: str | None = None
    # static mode (local development only): HS256 shared secret read from this env var
    static_secret_env: str | None = None
    algorithms: tuple[str, ...] = ("RS256", "ES256")
    user_claim: str = "sub"
    groups_claim: str = "groups"
    resource_server_url: str = "http://127.0.0.1:8000"
    leeway_seconds: int = 30

    @model_validator(mode="after")
    def _check_mode(self) -> AuthConfig:
        if self.mode == "jwks" and not self.jwks_url:
            raise ValueError("auth.jwks_url is required when auth.mode is 'jwks'")
        if self.mode == "static" and not self.static_secret_env:
            raise ValueError("auth.static_secret_env is required when auth.mode is 'static'")
        weak = [a for a in self.algorithms if not a.upper().startswith(_ASYMMETRIC_ALG_PREFIXES)]
        if self.mode == "jwks" and (weak or not self.algorithms):
            raise ValueError(f"auth.algorithms must be asymmetric (RS*/PS*/ES*/EdDSA) in jwks mode: {weak}")
        return self


class LoggingConfig(_Strict):
    audit_path: str = "logs/audit.jsonl"
    query_log_path: str = "logs/query_log.jsonl"
    retention_days: int = Field(183, ge=1)  # about 6 months (D10)


class ServerConfig(_Strict):
    host: str = "127.0.0.1"
    port: int = 8000
    cursor_secret_env: str = "GATEWAY_CURSOR_SECRET"  # noqa: S105 - env var name, not a secret
    chat_id_header: str = "x-openwebui-chat-id"
    # DNS-rebinding protection (MCP spec): Host and Origin values clients may use. ":*" = any port.
    allowed_hosts: tuple[str, ...] = ("127.0.0.1:*", "localhost:*")
    allowed_origins: tuple[str, ...] = ("http://127.0.0.1:*", "http://localhost:*")
    # Prometheus text at /metrics (FR-10.2). No auth of its own: enable only on an internal network.
    metrics_enabled: bool = False


class GatewayConfig(_Strict):
    server: ServerConfig = ServerConfig()
    auth: AuthConfig
    limits: Limits = Limits()
    logging: LoggingConfig = LoggingConfig()
    services: tuple[ServiceConfig, ...]

    def service(self, name: str) -> ServiceConfig | None:
        for s in self.services:
            if s.name == name:
                return s
        return None

    @model_validator(mode="after")
    def _unique_services(self) -> GatewayConfig:
        names = [s.name for s in self.services]
        if len(names) != len(set(names)):
            raise ValueError("service names must be unique")
        return self


def load_config(path: str | Path) -> GatewayConfig:
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    return GatewayConfig.model_validate(raw)
