from __future__ import annotations

import pytest

from query_gateway.config import Operation
from query_gateway.errors import Code, GatewayError
from query_gateway.guard import check_query, table_key_for
from tests.conftest import TODAY, access_for, make_config

CFG = make_config()
ANALYST = access_for(CFG, "g-analyst")
VIEWER = access_for(CFG, "g-viewer")
WRITER = access_for(CFG, "g-writer")
ORACLE = access_for(CFG, "g-finance", "svc_ora")

GOOD = "SELECT source_id, row_count FROM load_events WHERE dt = '2026-12-23'"


def rejected(sql: str, access=ANALYST) -> GatewayError:  # type: ignore[no-untyped-def]
    with pytest.raises(GatewayError) as info:
        check_query(sql, access, today=TODAY)
    return info.value


# --- parsing and statement types ------------------------------------------------


def test_good_query_passes_and_gets_limit() -> None:
    r = check_query(GOOD, ANALYST, today=TODAY)
    assert r.operation is Operation.SELECT
    assert r.tables == ["iceberg.demo.load_events"]
    assert "LIMIT 1001" in r.sql
    assert r.notes


def test_multi_statement() -> None:
    err = rejected(GOOD + "; DELETE FROM load_events")
    assert err.code is Code.MULTI_STATEMENT and err.retryable


def test_trailing_semicolon_is_fine() -> None:
    assert check_query(GOOD + ";", ANALYST, today=TODAY).tables


def test_parse_error_is_retryable() -> None:
    err = rejected("SELECT source_id FROM load_events WHERE (dt = '2026-12-23'")
    assert err.code is Code.SQL_PARSE_ERROR and err.retryable


def test_empty_sql() -> None:
    assert rejected("   ").code is Code.SQL_PARSE_ERROR


@pytest.mark.parametrize(
    "sql",
    [
        "SET SESSION iceberg.query_partition_filter_required = false",
        "EXPLAIN ANALYZE SELECT 1",
        "CALL system.flush_metadata_cache()",
        "GRANT SELECT ON load_events TO bob",
        "USE iceberg.other",
        "SHOW TABLES",
    ],
)
def test_forbidden_statements(sql: str) -> None:
    err = rejected(sql)
    assert err.code is Code.STATEMENT_FORBIDDEN and not err.retryable


def test_delete_by_read_only_role_is_operation_denied() -> None:
    err = rejected("DELETE FROM load_events WHERE dt = '2026-11-01'")
    assert err.code is Code.OPERATION_DENIED and not err.retryable
    assert "SELECT" in err.hint


def test_delete_by_writer_still_blocked_in_run_query() -> None:
    err = rejected("DELETE FROM load_events WHERE dt = '2026-11-01'", WRITER)
    assert err.code is Code.STATEMENT_FORBIDDEN


def test_dangerous_function_blocked() -> None:
    err = rejected("SELECT utl_http.request('http://x') FROM load_events WHERE dt = '2026-12-23'")
    assert err.code is Code.STATEMENT_FORBIDDEN


# --- tables ---------------------------------------------------------------------


def test_unregistered_table() -> None:
    err = rejected("SELECT a FROM iceberg.demo.unknown_tbl")
    assert err.code is Code.TABLE_NOT_ALLOWED
    assert err.details["table"] == "iceberg.demo.unknown_tbl"


def test_table_hidden_in_subquery() -> None:
    sql = (
        "SELECT source_id FROM load_events WHERE dt = '2026-12-23' "
        "AND source_id IN (SELECT x FROM iceberg.other.secret_table)"
    )
    assert rejected(sql, VIEWER).code is Code.TABLE_NOT_ALLOWED


def test_cte_name_is_not_a_table() -> None:
    sql = "WITH t AS (SELECT source_id FROM load_events WHERE dt = '2026-12-23') SELECT source_id FROM t"
    r = check_query(sql, ANALYST, today=TODAY)
    assert r.tables == ["iceberg.demo.load_events"]


def test_cte_body_still_needs_partition() -> None:
    sql = "WITH t AS (SELECT source_id FROM load_events) SELECT source_id FROM t"
    assert rejected(sql).code is Code.PARTITION_MISSING


def test_role_without_table_access() -> None:
    assert rejected("SELECT source_id FROM sources", VIEWER).code is Code.TABLE_NOT_ALLOWED


def test_table_key_for_defaults() -> None:
    svc = CFG.service("svc_demo")
    assert svc is not None
    assert table_key_for("load_events", svc) == "iceberg.demo.load_events"
    assert table_key_for("demo.load_events", svc) == "iceberg.demo.load_events"
    assert table_key_for("ICEBERG.DEMO.LOAD_EVENTS", svc) == "iceberg.demo.load_events"


# --- partition rules ------------------------------------------------------------


def test_partition_missing_has_example_hint() -> None:
    err = rejected("SELECT source_id FROM load_events")
    assert err.code is Code.PARTITION_MISSING and err.retryable
    assert "dt BETWEEN DATE '2026-12-17' AND DATE '2026-12-23'" in err.hint


def test_open_range_rejected() -> None:
    assert (
        rejected("SELECT source_id FROM load_events WHERE dt > '2000-01-01'").code is Code.PARTITION_UNBOUNDED
    )


def test_function_wrapped_partition_rejected() -> None:
    sql = "SELECT source_id FROM load_events WHERE substr(CAST(dt AS varchar), 1, 7) = '2026-12'"
    assert rejected(sql).code is Code.PARTITION_UNBOUNDED


def test_partition_under_or_rejected() -> None:
    sql = "SELECT source_id FROM load_events WHERE dt = '2026-12-23' OR source_id = 'A'"
    assert rejected(sql).code is Code.PARTITION_UNBOUNDED


def test_range_too_wide() -> None:
    sql = "SELECT source_id FROM load_events WHERE dt BETWEEN '2026-09-01' AND '2026-12-01'"
    err = rejected(sql)
    assert err.code is Code.PARTITION_RANGE_TOO_WIDE
    assert err.details["max_days"] == 31


@pytest.mark.parametrize(
    "where",
    [
        "dt = '2026-12-23'",
        "dt = DATE '2026-12-23'",
        "dt BETWEEN DATE '2026-12-01' AND DATE '2026-12-31'",
        "dt >= '2026-12-01' AND dt < '2027-01-01'",
        "'2026-12-01' <= dt AND dt <= '2026-12-10'",
        "dt IN ('2026-12-01', '2026-12-05')",
        "(dt >= '2026-12-01') AND (dt <= '2026-12-02') AND source_id = 'A'",
    ],
)
def test_allowed_partition_ranges(where: str) -> None:
    check_query(f"SELECT source_id FROM load_events WHERE {where}", ANALYST, today=TODAY)


def test_exactly_31_days_exclusive_upper_bound_passes() -> None:
    check_query(
        "SELECT source_id FROM load_events WHERE dt >= '2026-12-01' AND dt < '2027-01-01'",
        ANALYST,
        today=TODAY,
    )


def test_32_days_inclusive_fails() -> None:
    sql = "SELECT source_id FROM load_events WHERE dt BETWEEN '2026-12-01' AND '2027-01-01'"
    assert rejected(sql).code is Code.PARTITION_RANGE_TOO_WIDE


def test_join_requires_partition_for_each_partitioned_table() -> None:
    sql = (
        "SELECT e.source_id, s.source_id FROM load_events e JOIN sources s ON e.source_id = s.source_id "
        "WHERE e.dt = '2026-12-23'"
    )
    check_query(sql, ANALYST, today=TODAY)
    unbounded = sql.replace("e.dt", "s.dt")  # the condition must target the partitioned table's alias
    assert rejected(unbounded).code is Code.PARTITION_MISSING


def test_union_each_branch_checked() -> None:
    sql = (
        "SELECT source_id FROM load_events WHERE dt = '2026-12-23' "
        "UNION ALL SELECT source_id FROM load_events"
    )
    assert rejected(sql).code is Code.PARTITION_MISSING


def test_oracle_to_date_range() -> None:
    sql = (
        "SELECT amount FROM settlements WHERE settle_date >= TO_DATE('2026-12-01','YYYY-MM-DD') "
        "AND settle_date < TO_DATE('2026-12-08','YYYY-MM-DD')"
    )
    r = check_query(sql, ORACLE, today=TODAY)
    assert r.tables == ["settle.settlements"]
    assert "FETCH FIRST 1001 ROWS ONLY" in r.sql


def test_oracle_missing_partition() -> None:
    assert rejected("SELECT amount FROM settlements", ORACLE).code is Code.PARTITION_MISSING


# --- SELECT * and LIMIT ---------------------------------------------------------


def test_select_star_blocked() -> None:
    err = rejected("SELECT * FROM load_events WHERE dt = '2026-12-23'")
    assert err.code is Code.SELECT_STAR and "describe_table" in err.hint


def test_select_star_allowed_table() -> None:
    check_query("SELECT * FROM sources", ANALYST, today=TODAY)


def test_count_star_is_not_select_star() -> None:
    check_query("SELECT count(*) FROM load_events WHERE dt = '2026-12-23'", ANALYST, today=TODAY)


def test_small_limit_kept() -> None:
    r = check_query(GOOD + " LIMIT 10", ANALYST, today=TODAY)
    assert "LIMIT 10" in r.sql and not r.notes


def test_large_limit_lowered() -> None:
    r = check_query(GOOD + " LIMIT 50000", ANALYST, today=TODAY)
    assert "LIMIT 1001" in r.sql and "requested 50000" in r.notes[0]


def test_role_limit_override() -> None:
    r = check_query(GOOD, VIEWER, today=TODAY)
    assert "LIMIT 6" in r.sql


# --- regression: review findings (B1-B4) ----------------------------------------


def test_cte_in_inner_scope_does_not_hide_outer_table() -> None:
    sql = (
        "SELECT p.x FROM payroll p CROSS JOIN "
        "(WITH payroll AS (SELECT source_id FROM sources) SELECT source_id FROM payroll) s"
    )
    err = rejected(sql)
    assert err.code is Code.TABLE_NOT_ALLOWED and err.details["table"] == "iceberg.demo.payroll"


def test_cte_in_inner_scope_does_not_skip_partition_check() -> None:
    sql = (
        "SELECT source_id FROM load_events CROSS JOIN (WITH load_events AS "
        "(SELECT source_id FROM iceberg.demo.load_events WHERE dt = '2026-12-01') "
        "SELECT source_id FROM load_events) s"
    )
    assert rejected(sql).code is Code.PARTITION_MISSING


def test_later_cte_name_is_a_real_table_inside_earlier_cte() -> None:
    sql = "WITH a AS (SELECT x FROM payroll), payroll AS (SELECT 1 AS x) SELECT x FROM a"
    assert rejected(sql).code is Code.TABLE_NOT_ALLOWED


def test_recursive_cte_rejected() -> None:
    sql = "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT n FROM r"
    assert rejected(sql).code in (Code.STATEMENT_FORBIDDEN, Code.TABLE_NOT_ALLOWED)


def test_self_join_needs_bound_on_each_alias() -> None:
    sql = (
        "SELECT a.source_id FROM load_events a CROSS JOIN load_events AS load_events "
        "WHERE load_events.dt = '2026-12-01'"
    )
    assert rejected(sql).code is Code.PARTITION_MISSING


def test_unqualified_partition_column_with_two_sources_rejected() -> None:
    sql = (
        "SELECT e.source_id FROM load_events e JOIN sources s ON e.source_id = s.source_id "
        "WHERE dt = '2026-12-01'"
    )
    err = rejected(sql)
    assert err.code is Code.PARTITION_MISSING and "alias 'e'" in err.hint


@pytest.mark.parametrize(
    "where",
    [
        "dt >= date_add('day', -10000, DATE '2026-12-01') AND dt <= DATE '2026-12-01'",
        "dt BETWEEN DATE '2026-12-01' - INTERVAL '9999' DAY AND DATE '2026-12-01'",
        "dt BETWEEN DATE '2026-01-01' AND DATE '2026-01-01' + INTERVAL '400' DAY",
        "dt >= current_date - INTERVAL '1' DAY AND dt <= current_date",
    ],
)
def test_computed_bounds_are_not_trusted(where: str) -> None:
    assert rejected(f"SELECT source_id FROM load_events WHERE {where}").code is Code.PARTITION_UNBOUNDED


def test_inverted_range_rejected() -> None:
    sql = "SELECT source_id FROM load_events WHERE dt >= '2026-12-31' AND dt <= '2026-12-01'"
    assert rejected(sql).code is Code.PARTITION_UNBOUNDED


def test_table_function_rejected() -> None:
    sql = "SELECT x.a FROM sources CROSS JOIN TABLE(query(query => 'select * from secret')) x"
    assert rejected(sql).code is Code.STATEMENT_FORBIDDEN


def test_unnest_allowed() -> None:
    sql = "SELECT s.source_id, u.v FROM sources s CROSS JOIN UNNEST(ARRAY[1, 2]) AS u(v)"
    check_query(sql, ANALYST, today=TODAY)


def test_sensitive_output_positions() -> None:
    base = "FROM load_events WHERE dt = '2026-12-23'"
    assert check_query(f"SELECT source_id, owner_email AS e {base}", ANALYST, today=TODAY).masked_outputs == {
        1
    }
    assert check_query(f"SELECT source_id {base}", ANALYST, today=TODAY).masked_outputs == frozenset()
    sub = f"SELECT e FROM (SELECT owner_email AS e {base}) t"
    assert check_query(sub, ANALYST, today=TODAY).masked_outputs is None


def test_second_statement_after_comment() -> None:
    sql = GOOD + " -- note\n; DELETE FROM load_events WHERE dt = '2026-12-01'"
    assert rejected(sql).code is Code.MULTI_STATEMENT
    commented = GOOD + " /* ; DELETE FROM load_events */"
    assert check_query(commented, ANALYST, today=TODAY).tables == ["iceberg.demo.load_events"]


# --- regression: second review ----------------------------------------------------


def test_table_column_alias_list_rejected() -> None:
    sql = "SELECT t.source_id FROM load_events AS t(d0, source_id, row_count, dt) WHERE t.dt = '2026-12-23'"
    assert rejected(sql).code is Code.STATEMENT_FORBIDDEN


@pytest.mark.parametrize(
    "sql",
    [
        "WITH a AS (SELECT source_id FROM sources) SELECT source_id FROM load_events WHERE dt = '2026-12-23'",
        "WITH a AS (SELECT source_id FROM load_events WHERE dt = '2026-12-23'), "
        "b AS (SELECT source_id FROM load_events WHERE dt = '2026-12-22') "
        "SELECT source_id FROM a UNION ALL SELECT source_id FROM b",
    ],
)
def test_common_cte_queries_pass(sql: str) -> None:
    check_query(sql, ANALYST, today=TODAY)


@pytest.mark.parametrize(
    "where",
    [
        "settle_date = DATE '2026-12-23'",
        "settle_date >= TIMESTAMP '2026-12-01 00:00:00' AND settle_date < TIMESTAMP '2026-12-08 00:00:00'",
        "settle_date BETWEEN TO_DATE('2026-12-01', 'YYYY-MM-DD') AND TO_DATE('2026-12-07', 'YYYY-MM-DD')",
    ],
)
def test_oracle_date_literals_are_bounds(where: str) -> None:
    check_query(f"SELECT amount FROM settlements WHERE {where}", ORACLE, today=TODAY)


def test_non_iso_date_format_not_trusted() -> None:
    sql = (
        "SELECT amount FROM settlements WHERE settle_date >= TO_DATE('2026-01-01','YYYY-DD-MM') "
        "AND settle_date < TO_DATE('2026-01-12','YYYY-DD-MM')"
    )
    assert rejected(sql, ORACLE).code is Code.PARTITION_UNBOUNDED


def test_count_star_does_not_mask_everything() -> None:
    sql = "SELECT source_id, count(*) AS n FROM load_events WHERE dt = '2026-12-23' GROUP BY source_id"
    assert check_query(sql, ANALYST, today=TODAY).masked_outputs == frozenset()


def test_partition_hint_mentions_where_clause() -> None:
    sql = (
        "SELECT e.source_id FROM load_events e JOIN sources s "
        "ON e.source_id = s.source_id AND e.dt = '2026-12-23'"
    )
    err = rejected(sql)
    assert err.code is Code.PARTITION_MISSING and "WHERE clause" in err.hint


@pytest.mark.parametrize(
    ("where", "ok"),
    [
        ("ymd >= '0' AND ymd <= '9'", False),
        ("ymd >= '2000-01-01' AND ymd <= 'zzzz'", False),
        ("ymd IN ('20261201', '20261202')", True),
        ("ymd = 'latest'", True),
        ("ymd BETWEEN '20261201' AND '20261205'", True),
        ("ymd BETWEEN '20260101' AND '20261205'", False),
    ],
)
def test_string_partition_ranges(where: str, ok: bool) -> None:
    sql = f"SELECT x FROM raw_logs WHERE {where}"
    if ok:
        check_query(sql, ANALYST, today=TODAY)
    else:
        assert rejected(sql).code in (Code.PARTITION_UNBOUNDED, Code.PARTITION_RANGE_TOO_WIDE)
