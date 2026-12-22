from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from query_gateway.audit import AuditRecord, QueryLogRecord
from query_gateway.authz import Access, resolve_access
from query_gateway.backends.base import ColumnInfo, TableInfo
from query_gateway.backends.fake import FakeBackend
from query_gateway.config import GatewayConfig
from query_gateway.identity import Identity
from query_gateway.results import CursorCodec, ResultCache
from query_gateway.service import GatewayService
from query_gateway.state import InMemoryChatStateStore

TODAY = date(2026, 12, 23)
SECRET = "x" * 40


def make_config(**overrides: Any) -> GatewayConfig:
    raw: dict[str, Any] = {
        "auth": {
            "mode": "static",
            "static_secret_env": "TEST_JWT_SECRET",
            "issuer": "http://issuer.test",
            "audience": "query-gateway",
        },
        "services": [
            {
                "name": "svc_demo",
                "engine": "trino",
                "default_catalog": "iceberg",
                "default_schema": "demo",
                "tables": [
                    {
                        "name": "iceberg.demo.load_events",
                        "description": "daily load results",
                        "partition_column": "dt",
                        "sensitive_columns": ["owner_email"],
                    },
                    {
                        "name": "iceberg.demo.sources",
                        "description": "source master",
                        "allow_select_star": True,
                    },
                    {"name": "iceberg.other.secret_table", "description": "not for viewers"},
                    {
                        "name": "iceberg.demo.raw_logs",
                        "description": "raw logs partitioned by a yyyymmdd string",
                        "partition_column": "ymd",
                        "partition_type": "string",
                    },
                ],
                "roles": [
                    {
                        "name": "analyst",
                        "groups": ["g-analyst"],
                        "operations": ["SELECT"],
                        "log_level": "full",
                    },
                    {
                        "name": "viewer",
                        "groups": ["g-viewer"],
                        "operations": ["SELECT"],
                        "tables": ["iceberg.demo.load_events"],
                        "scope": "Only rows of source A.",
                        "log_level": "off",
                        "limits": {"max_rows": 5, "page_size": 2},
                    },
                    {"name": "writer", "groups": ["g-writer"], "operations": ["SELECT", "DELETE"]},
                ],
            },
            {
                "name": "svc_ora",
                "engine": "oracle",
                "default_schema": "settle",
                "tables": [
                    {"name": "settle.settlements", "partition_column": "settle_date"},
                ],
                "roles": [{"name": "finance", "groups": ["g-finance"]}],
            },
        ],
    }
    raw.update(overrides)
    return GatewayConfig.model_validate(raw)


@pytest.fixture
def cfg() -> GatewayConfig:
    return make_config()


def access_for(cfg: GatewayConfig, group: str, service: str = "svc_demo") -> Access:
    svc = cfg.service(service)
    assert svc is not None
    return resolve_access(Identity("u", frozenset({group}), "c1"), svc, cfg.limits)


class ListSink:
    def __init__(self) -> None:
        self.records: list[Any] = []

    def write(self, record: AuditRecord | QueryLogRecord) -> None:
        self.records.append(record)

    def purge_older_than(self, cutoff: datetime) -> int:
        return 0


def demo_backend(rows: int = 3) -> FakeBackend:
    cols = [
        ColumnInfo("dt", "date", "partition"),
        ColumnInfo("source_id", "varchar"),
        ColumnInfo("row_count", "bigint"),
        ColumnInfo("owner_email", "varchar"),
    ]
    return FakeBackend(
        tables={
            "iceberg.demo.load_events": TableInfo("iceberg.demo.load_events", cols, ["dt"]),
            "iceberg.demo.sources": TableInfo("iceberg.demo.sources", [ColumnInfo("source_id", "varchar")]),
        },
        rows={"iceberg.demo.load_events": [["2026-12-23", f"S{i}", i, f"u{i}@x"] for i in range(rows)]},
    )


class Harness:
    def __init__(self, cfg: GatewayConfig, backend: FakeBackend) -> None:
        self.cfg = cfg
        self.backend = backend
        self.audit = ListSink()
        self.qlog = ListSink()
        self.svc = GatewayService(
            cfg,
            backends={"svc_demo": backend, "svc_ora": FakeBackend()},
            state=InMemoryChatStateStore(),
            audit=self.audit,
            query_log=self.qlog,
            cursors=CursorCodec(SECRET.encode()),
            results=ResultCache(ttl_seconds=600),
            now=lambda tz: datetime(2026, 12, 23, 9, 0, tzinfo=ZoneInfo("Asia/Seoul")),
        )


@pytest.fixture
def harness(cfg: GatewayConfig) -> Harness:
    return Harness(cfg, demo_backend())


def ident(group: str = "g-analyst", user: str = "alice", chat: str = "chat-1") -> Identity:
    return Identity(user, frozenset({group}), chat)
