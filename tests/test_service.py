from __future__ import annotations

import json

import pytest

from query_gateway.errors import Code, GatewayError
from query_gateway.service import DATA_MARKER
from tests.conftest import Harness, demo_backend, ident, make_config

GOOD = "SELECT source_id, row_count FROM load_events WHERE dt = '2026-12-23'"


async def expect_error(coro) -> GatewayError:  # type: ignore[no-untyped-def]
    with pytest.raises(GatewayError) as info:
        await coro
    return info.value


# --- access -------------------------------------------------------------------


async def test_permissions_show_role_limits_and_today(harness: Harness) -> None:
    out = await harness.svc.get_my_permissions(ident(), "svc_demo")
    assert out["role"] == "analyst"
    assert out["operations"] == ["SELECT"]
    assert out["today"] == "2026-12-23"
    assert out["limits"]["max_rows"] == 1000
    assert "run_query" in out["tools"]


async def test_unknown_group_is_forbidden(harness: Harness) -> None:
    err = await expect_error(harness.svc.get_my_permissions(ident("g-nobody"), "svc_demo"))
    assert err.code is Code.FORBIDDEN_SERVICE
    assert harness.audit.records[-1].verdict == "rejected"


async def test_unknown_service(harness: Harness) -> None:
    err = await expect_error(harness.svc.list_tables(ident(), "svc_nope"))
    assert err.code is Code.FORBIDDEN_SERVICE


async def test_list_tables_respects_role(harness: Harness) -> None:
    analyst = await harness.svc.list_tables(ident(), "svc_demo")
    viewer = await harness.svc.list_tables(ident("g-viewer"), "svc_demo")
    assert len(analyst["tables"]) == 4
    assert [t["table"] for t in viewer["tables"]] == ["iceberg.demo.load_events"]
    assert viewer["scope"]


async def test_list_tables_keyword_and_schema(harness: Harness) -> None:
    out = await harness.svc.list_tables(ident(), "svc_demo", keyword="master")
    assert [t["table"] for t in out["tables"]] == ["iceberg.demo.sources"]
    out = await harness.svc.list_tables(ident(), "svc_demo", schema="iceberg.other")
    assert [t["table"] for t in out["tables"]] == ["iceberg.other.secret_table"]
    err = await expect_error(harness.svc.list_tables(ident("g-viewer"), "svc_demo", schema="iceberg.other"))
    assert err.code is Code.TABLE_NOT_ALLOWED


# --- describe_table and the context precondition ---------------------------------


async def test_describe_returns_partition_rule(harness: Harness) -> None:
    out = await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    assert out["partition_column"] == "dt"
    assert out["max_partition_days"] == 31
    assert "dt" in out["rule"]
    assert {c["name"] for c in out["columns"]} >= {"dt", "source_id"}


async def test_describe_forbidden_table(harness: Harness) -> None:
    err = await expect_error(harness.svc.describe_table(ident("g-viewer"), "svc_demo", "sources"))
    assert err.code is Code.TABLE_NOT_ALLOWED


async def test_run_query_requires_describe_first(harness: Harness) -> None:
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", GOOD))
    assert err.code is Code.CONTEXT_REQUIRED
    assert "iceberg.demo.load_events" in err.hint
    assert err.retryable and err.attempt is None  # flow correction: not counted
    assert harness.svc.state.failures("alice", "chat-1") == 0
    assert not [c for c in harness.backend.calls if c[0] == "execute"]


async def test_describe_is_per_chat(harness: Harness) -> None:
    await harness.svc.describe_table(ident(chat="chat-1"), "svc_demo", "load_events")
    err = await expect_error(harness.svc.run_query(ident(chat="chat-2"), "svc_demo", GOOD))
    assert err.code is Code.CONTEXT_REQUIRED


# --- run_query ------------------------------------------------------------------


async def test_run_query_happy_path(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    out = await harness.svc.run_query(ident(), "svc_demo", GOOD)
    assert out.startswith("ok: showing 1-3 of 3 rows")
    assert "next_page" not in out
    executed = next(c[1] for c in harness.backend.calls if c[0] == "execute")
    assert "LIMIT 1001" in executed
    assert harness.audit.records[-1].verdict == "ok"


async def test_validate_query_does_not_execute(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    out = await harness.svc.validate_query(ident(), "svc_demo", GOOD)
    assert out["verdict"] == "pass"
    assert not [c for c in harness.backend.calls if c[0] == "execute"]


async def test_read_only_user_delete_is_denied_and_not_counted(harness: Harness) -> None:
    sql = "DELETE FROM load_events WHERE dt = '2026-12-01'"
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", sql))
    assert err.code is Code.OPERATION_DENIED and not err.retryable
    assert harness.svc.state.failures("alice", "chat-1") == 0


async def test_retry_budget_exhausts(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    bad = "SELECT source_id FROM load_events"
    for attempt in (1, 2):
        err = await expect_error(harness.svc.run_query(ident(), "svc_demo", bad))
        assert err.code is Code.PARTITION_MISSING and err.attempt == attempt and err.retryable
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", bad))
    assert err.attempt == 3 and not err.retryable and "last allowed attempt" in err.hint
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", GOOD))
    assert err.code is Code.RETRY_EXHAUSTED


async def test_success_resets_budget(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    await expect_error(harness.svc.run_query(ident(), "svc_demo", "SELECT source_id FROM load_events"))
    await harness.svc.run_query(ident(), "svc_demo", GOOD)
    assert harness.svc.state.failures("alice", "chat-1") == 0


async def test_db_error_is_mapped(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    harness.backend.fail_next = (
        "line 1:8: Column 'sourceid' cannot be resolved\n  at io.trino.Foo(Foo.java:1)"
    )
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", GOOD))
    assert err.code is Code.DB_SYNTAX_ERROR and err.source.value == "db"
    assert err.db_error is not None and "Foo.java" not in err.db_error
    assert err.attempt == 1


async def test_db_permission_error_not_retryable(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    harness.backend.fail_next = "Access Denied: Cannot select from table iceberg.demo.load_events"
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", GOOD))
    assert err.code is Code.DB_PERMISSION_DENIED and not err.retryable


async def test_unexpected_exception_becomes_internal(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")

    def boom(sql: str, user: str) -> None:
        raise RuntimeError("secret detail")

    harness.backend.on_execute = boom  # type: ignore[assignment]
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", GOOD))
    assert err.code is Code.INTERNAL and "secret detail" not in err.to_json()


# --- pagination -----------------------------------------------------------------


async def test_pagination_and_truncation() -> None:
    h = Harness(make_config(), demo_backend(rows=7))
    viewer = ident("g-viewer")  # max_rows 5, page_size 2
    await h.svc.describe_table(viewer, "svc_demo", "load_events")
    first = await h.svc.run_query(viewer, "svc_demo", GOOD)
    assert first.startswith("ok: showing 1-2 of 5+ rows\ntruncated: the result had more than 5 rows")
    assert "S0,0" in first and "S1,1" in first
    assert "scope: Only rows of source A." in first
    cursor = first.split("next_page: ")[1].splitlines()[0]
    second = await h.svc.fetch_page(viewer, "svc_demo", cursor)
    assert "showing 3-4 of 5+" in second and "S2,2" in second and "S3,3" in second
    cursor = second.split("next_page: ")[1].splitlines()[0]
    third = await h.svc.fetch_page(viewer, "svc_demo", cursor)
    assert "showing 5-5" in third and "S4,4" in third and "next_page" not in third


async def test_cursor_bound_to_user() -> None:
    h = Harness(make_config(), demo_backend(rows=7))
    viewer = ident("g-viewer")
    await h.svc.describe_table(viewer, "svc_demo", "load_events")
    first = await h.svc.run_query(viewer, "svc_demo", GOOD)
    cursor = first.split("next_page: ")[1].splitlines()[0]
    err = await expect_error(h.svc.fetch_page(ident("g-viewer", user="mallory"), "svc_demo", cursor))
    assert err.code is Code.CURSOR_INVALID
    err = await expect_error(
        h.svc.fetch_page(viewer, "svc_demo", cursor[:-1] + ("0" if cursor[-1] != "0" else "1"))
    )
    assert err.code is Code.CURSOR_INVALID


# --- logging --------------------------------------------------------------------


async def test_query_log_full_level_masks_sensitive_columns(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    await harness.svc.run_query(ident(), "svc_demo", GOOD)
    record = harness.qlog.records[-1]
    assert record.level == "full" and record.sql
    assert record.result_sample is not None
    email_idx = record.result_sample["columns"].index("owner_email")
    assert all(r[email_idx] == "***" for r in record.result_sample["rows"])


async def test_query_log_off_level_writes_nothing() -> None:
    h = Harness(make_config(), demo_backend())
    viewer = ident("g-viewer")
    await h.svc.describe_table(viewer, "svc_demo", "load_events")
    await h.svc.run_query(viewer, "svc_demo", GOOD)
    assert h.qlog.records == []
    assert h.audit.records  # audit is always on


async def test_error_contract_shape(harness: Harness) -> None:
    err = await expect_error(harness.svc.run_query(ident(), "svc_demo", "SELECT 1; SELECT 2"))
    body = json.loads(err.to_json())
    assert body["ok"] is False
    assert {"error_code", "source", "message", "hint", "retryable", "attempt", "max_attempts"} <= body.keys()


# --- regression: review findings ------------------------------------------------


async def test_alias_does_not_bypass_masking(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    await harness.svc.run_query(
        ident(), "svc_demo", "SELECT source_id, owner_email AS e FROM load_events WHERE dt = '2026-12-23'"
    )
    sample = harness.qlog.records[-1].result_sample
    assert sample is not None
    # the fake backend returns all four columns; every value derived from owner_email must be masked
    assert all("@" not in str(v) for row in sample["rows"] for v in row)


async def test_audit_records_row_counts(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    await harness.svc.run_query(ident(), "svc_demo", GOOD)
    assert harness.audit.records[-1].tool == "run_query" and harness.audit.records[-1].rows == 3
    await harness.svc.list_tables(ident(), "svc_demo")
    assert harness.audit.records[-1].rows is None


async def test_retry_exhausted_is_logged(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    for _ in range(3):
        await expect_error(harness.svc.run_query(ident(), "svc_demo", "SELECT source_id FROM load_events"))
    await expect_error(harness.svc.run_query(ident(), "svc_demo", GOOD))
    assert harness.qlog.records[-1].error_code == "GW_RETRY_EXHAUSTED"


async def test_hourly_cap_across_chats() -> None:
    h = Harness(make_config(limits={"max_failures_per_hour": 4}), demo_backend())
    bad = "SELECT source_id FROM load_events"
    for chat in ("c1", "c2"):
        await h.svc.describe_table(ident(chat=chat), "svc_demo", "load_events")
        for _ in range(2):
            await expect_error(h.svc.run_query(ident(chat=chat), "svc_demo", bad))
    await h.svc.describe_table(ident(chat="c3"), "svc_demo", "load_events")
    err = await expect_error(h.svc.run_query(ident(chat="c3"), "svc_demo", GOOD))
    assert err.code is Code.RETRY_EXHAUSTED and "hour" in err.message


async def test_cursor_bound_to_role() -> None:
    # same user, same chat, but a different role (e.g. after the group changed) -> invalid
    cfg = make_config()
    h = Harness(cfg, demo_backend(rows=7))
    viewer = ident("g-viewer")
    await h.svc.describe_table(viewer, "svc_demo", "load_events")
    first = await h.svc.run_query(viewer, "svc_demo", GOOD)
    cursor = first.split("next_page: ")[1].splitlines()[0]
    err = await expect_error(h.svc.fetch_page(ident("g-analyst"), "svc_demo", cursor))
    assert err.code is Code.CURSOR_INVALID
    assert "alice" not in cursor


async def test_metadata_cache_is_per_user(harness: Harness) -> None:
    await harness.svc.describe_table(ident(user="alice"), "svc_demo", "load_events")
    await harness.svc.describe_table(ident(user="bob"), "svc_demo", "load_events")
    assert [c for c in harness.backend.calls if c[0] == "describe"] == [
        ("describe", "iceberg.demo.load_events")
    ] * 2


async def test_page_byte_cap() -> None:
    from tests.conftest import demo_backend as make

    backend = make(rows=50)
    backend.rows["iceberg.demo.load_events"] = [["2026-12-23", "x" * 600, i, "e"] for i in range(50)]
    h = Harness(make_config(limits={"max_page_bytes": 2048}), backend)
    await h.svc.describe_table(ident(), "svc_demo", "load_events")
    out = await h.svc.run_query(ident(), "svc_demo", GOOD)
    assert "page shortened" in out and "next_page" in out
    csv_part = out.split(DATA_MARKER + "\n", 1)[1]
    assert len(csv_part.encode()) <= 2048


async def test_today_uses_service_timezone() -> None:
    from datetime import UTC, datetime

    from query_gateway.backends.fake import FakeBackend
    from query_gateway.results import CursorCodec, ResultCache
    from query_gateway.service import GatewayService
    from query_gateway.state import InMemoryChatStateStore
    from tests.conftest import SECRET, ListSink

    # 2026-12-22 16:30 UTC is already 2026-12-23 01:30 in Asia/Seoul
    svc = GatewayService(
        make_config(),
        backends={"svc_demo": FakeBackend()},
        state=InMemoryChatStateStore(),
        audit=ListSink(),
        query_log=ListSink(),
        cursors=CursorCodec(SECRET.encode()),
        results=ResultCache(ttl_seconds=60),
        now=lambda tz: datetime(2026, 12, 22, 16, 30, tzinfo=UTC).astimezone(tz),
    )
    out = await svc.get_my_permissions(ident(), "svc_demo")
    assert out["today"] == "2026-12-23"


async def test_huge_cell_is_clipped() -> None:
    backend = demo_backend(rows=1)
    backend.rows["iceberg.demo.load_events"] = [["2026-12-23", "x" * 50_000, 1, "e"]]
    h = Harness(make_config(), backend)
    await h.svc.describe_table(ident(), "svc_demo", "load_events")
    out = await h.svc.run_query(ident(), "svc_demo", GOOD)
    assert "...[truncated]" in out and len(out) < 5000
