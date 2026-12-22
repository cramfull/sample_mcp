from __future__ import annotations

import json

import pytest

from query_gateway.errors import Code, GatewayError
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
    assert len(analyst["tables"]) == 3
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
    assert err.retryable and err.attempt == 1
    assert not [c for c in harness.backend.calls if c[0] == "execute"]


async def test_describe_is_per_chat(harness: Harness) -> None:
    await harness.svc.describe_table(ident(chat="chat-1"), "svc_demo", "load_events")
    err = await expect_error(harness.svc.run_query(ident(chat="chat-2"), "svc_demo", GOOD))
    assert err.code is Code.CONTEXT_REQUIRED


# --- run_query ------------------------------------------------------------------


async def test_run_query_happy_path(harness: Harness) -> None:
    await harness.svc.describe_table(ident(), "svc_demo", "load_events")
    out = await harness.svc.run_query(ident(), "svc_demo", GOOD)
    assert out.startswith("ok: 3 rows, showing 1-3")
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
    assert first.startswith("ok: 5 rows (more rows existed; the row cap was reached), showing 1-2")
    assert "scope: Only rows of source A." in first
    cursor = first.split("next_page: ")[1].splitlines()[0]
    second = await h.svc.fetch_page(viewer, "svc_demo", cursor)
    assert "showing 3-4" in second
    cursor = second.split("next_page: ")[1].splitlines()[0]
    third = await h.svc.fetch_page(viewer, "svc_demo", cursor)
    assert "showing 5-5" in third and "next_page" not in third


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
