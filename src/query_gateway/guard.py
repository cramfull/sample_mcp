"""Static checks on AI-generated SQL (FR-4).

The guard is the first filter, not the last: engine-side limits (partition-filter-required,
scan limits, read-only accounts) must stay on (NFR-2). Plan-based checks (EXPLAIN) come later (P2).
Anything the guard cannot prove safe is rejected, with a hint that says how to fix the query.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from query_gateway.authz import Access
from query_gateway.config import Operation, ServiceConfig, TableConfig
from query_gateway.errors import Code, GatewayError

_OPERATION_TYPES: tuple[tuple[type[exp.Expr], Operation], ...] = (
    (exp.Select, Operation.SELECT),
    (exp.SetOperation, Operation.SELECT),
    (exp.Insert, Operation.INSERT),
    (exp.Update, Operation.UPDATE),
    (exp.Delete, Operation.DELETE),
    (exp.Merge, Operation.MERGE),
    (exp.Create, Operation.DDL),
    (exp.Drop, Operation.DDL),
    (exp.Alter, Operation.DDL),
    (exp.TruncateTable, Operation.DDL),
)

# Function-name prefixes that can reach outside the query (network, files, PL/SQL packages).
_FORBIDDEN_FUNCTION_PREFIXES = ("dbms_", "utl_", "sys.", "sys_context", "http", "system.")

_DATE_FORMATS = ("%Y-%m-%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")


@dataclass
class GuardResult:
    sql: str  # the SQL to execute (LIMIT may have been added or lowered)
    operation: Operation
    tables: list[str]
    notes: list[str] = field(default_factory=list)


def check_query(sql: str, access: Access, *, today: date) -> GuardResult:
    service = access.service
    tree = _parse_single(sql, service.dialect)
    operation = _classify(tree)

    if operation is not Operation.SELECT:
        access.require_operation(operation)
        # Writes are allowed only through the approval flow (FR-11, P3), never through run_query.
        raise GatewayError(
            Code.STATEMENT_FORBIDDEN,
            f"{operation.value} statements cannot run through this tool",
            hint="Changes must go through the approval flow, which is not available yet. "
            "Tell the user the change cannot be made here.",
        )
    access.require_operation(Operation.SELECT)
    _reject_dangerous_constructs(tree)

    tables = _referenced_tables(tree, service)
    if not tables:
        raise GatewayError(
            Code.TABLE_NOT_ALLOWED,
            "the query reads no registered table",
            hint="Query one of the tables from list_tables.",
        )
    for key in tables:
        access.require_table(key)

    for select in tree.find_all(exp.Select):
        _check_select(select, service, access, today)

    notes: list[str] = []
    final = _apply_row_limit(tree, access.limits.max_rows, notes)
    return GuardResult(
        sql=final.sql(dialect=service.dialect), operation=operation, tables=tables, notes=notes
    )


# ---------------------------------------------------------------- parsing and classification


def _parse_single(sql: str, dialect: str) -> exp.Expr:
    if not sql or not sql.strip():
        raise GatewayError(Code.SQL_PARSE_ERROR, "empty SQL", hint="Send one SELECT statement.")
    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except ParseError as exc:
        first = exc.errors[0]["description"] if exc.errors else "syntax error"
        raise GatewayError(
            Code.SQL_PARSE_ERROR,
            f"could not parse SQL as {dialect}: {first}",
            hint=f"Fix the syntax. The engine is {dialect}; use its SQL dialect.",
        ) from None
    if len(statements) != 1:
        raise GatewayError(
            Code.MULTI_STATEMENT,
            f"expected exactly one statement, got {len(statements)}",
            hint="Send a single SELECT statement without ';' separators.",
        )
    return statements[0]


def _classify(tree: exp.Expr) -> Operation:
    for node_type, op in _OPERATION_TYPES:
        if isinstance(tree, node_type):
            return op
    raise GatewayError(
        Code.STATEMENT_FORBIDDEN,
        f"statement type '{type(tree).__name__}' is not allowed",
        hint="Only SELECT queries are allowed. Session settings, EXPLAIN, CALL, GRANT, USE and "
        "similar statements are blocked.",
    )


def _reject_dangerous_constructs(tree: exp.Expr) -> None:
    for node in tree.walk():
        if isinstance(node, exp.Into):
            raise GatewayError(
                Code.STATEMENT_FORBIDDEN, "SELECT ... INTO is not allowed", hint="Remove INTO."
            )
        if isinstance(node, exp.Lock):
            raise GatewayError(
                Code.STATEMENT_FORBIDDEN,
                "SELECT ... FOR UPDATE is not allowed",
                hint="Remove the FOR UPDATE clause.",
            )
        if isinstance(node, exp.Dot) and isinstance(node.expression, exp.Func):
            # pkg.func(...) / schema.udf(...): PL/SQL packages and UDFs can reach outside the DB.
            raise GatewayError(
                Code.STATEMENT_FORBIDDEN,
                f"qualified function call '{node.sql()[:80]}' is not allowed",
                hint="Use built-in SQL functions only, without a package or schema prefix.",
            )
        if isinstance(node, exp.Func):
            name = (node.sql_name() if not isinstance(node, exp.Anonymous) else str(node.name)).lower()
            if name.startswith(_FORBIDDEN_FUNCTION_PREFIXES):
                raise GatewayError(
                    Code.STATEMENT_FORBIDDEN,
                    f"function '{name}' is not allowed",
                    hint="Use plain SQL functions only.",
                )
        if isinstance(node, exp.Command):  # pragma: no cover - top level is rejected earlier
            raise GatewayError(Code.STATEMENT_FORBIDDEN, "embedded command is not allowed")


# ---------------------------------------------------------------- tables


def _cte_names(tree: exp.Expr) -> set[str]:
    return {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}


def _table_key(table: exp.Table, service: ServiceConfig) -> str:
    name = table.name
    db = table.db or ""
    catalog = table.catalog or ""
    if service.engine == "trino":
        catalog = catalog or (service.default_catalog or "")
        db = db or (service.default_schema or "")
        parts = [catalog, db, name]
    else:
        db = db or (service.default_schema or "")
        parts = [db, name]
    return ".".join(p for p in parts if p).lower()


def table_key_for(name: str, service: ServiceConfig) -> str:
    """Normalize a user-supplied table name (e.g. 'load_events', 'demo.load_events') to a config key."""
    table = exp.to_table(name.strip(), dialect=service.dialect)
    if not isinstance(table, exp.Table) or not table.name:
        raise ValueError(f"not a table name: {name!r}")
    return _table_key(table, service)


def _referenced_tables(tree: exp.Expr, service: ServiceConfig) -> list[str]:
    ctes = _cte_names(tree)
    keys: list[str] = []
    for table in tree.find_all(exp.Table):
        if not table.name:
            continue
        if not table.db and not table.catalog and table.name.lower() in ctes:
            continue
        key = _table_key(table, service)
        if key not in keys:
            keys.append(key)
    return keys


# ---------------------------------------------------------------- per-SELECT checks


def _direct_tables(select: exp.Select) -> list[exp.Table]:
    """Tables read directly by this SELECT (its FROM and JOINs), not by nested subqueries."""
    out: list[exp.Table] = []
    from_ = select.args.get("from_") or select.args.get("from")
    sources: list[exp.Expr] = []
    if from_ is not None:
        sources.append(from_.this)
    for join in select.args.get("joins") or []:
        sources.append(join.this)
    for src in sources:
        if isinstance(src, exp.Table):
            out.append(src)
    return out


def _check_select(select: exp.Select, service: ServiceConfig, access: Access, today: date) -> None:
    ctes = _cte_names(select.root())
    for table in _direct_tables(select):
        if not table.db and not table.catalog and table.name.lower() in ctes:
            continue
        cfg = service.table(_table_key(table, service))
        if cfg is None:
            continue  # already rejected by require_table; defensive
        _check_select_star(select, cfg)
        if cfg.partition_column:
            max_days = cfg.max_partition_days or access.limits.max_partition_days
            _check_partition(select, table, cfg, max_days, today)


def _check_select_star(select: exp.Select, cfg: TableConfig) -> None:
    if cfg.allow_select_star:
        return
    for projection in select.expressions:
        if isinstance(projection, exp.Star) or (isinstance(projection, exp.Column) and projection.is_star):
            raise GatewayError(
                Code.SELECT_STAR,
                f"SELECT * is not allowed on {cfg.name}",
                hint=f"List only the columns you need. Use describe_table('{cfg.name}') to see the columns.",
            )


def _conjuncts(condition: exp.Expr | None) -> list[exp.Expr]:
    if condition is None:
        return []
    if isinstance(condition, exp.And):
        return _conjuncts(condition.left) + _conjuncts(condition.right)
    if isinstance(condition, exp.Paren):
        return _conjuncts(condition.this)
    return [condition]


def _is_partition_column(node: exp.Expr, column: str, table: exp.Table) -> bool:
    if not isinstance(node, exp.Column) or node.name.lower() != column.lower():
        return False
    qualifier = node.table.lower()
    return qualifier in ("", table.alias_or_name.lower(), table.name.lower())


def _literal_value(node: exp.Expr, partition_type: str) -> date | float | str | None:
    """Constant value of a literal-only expression: '2026-12-01', DATE '...', TO_DATE(...)."""
    if node.find(exp.Column) is not None:
        return None
    literal = node if isinstance(node, exp.Literal) else node.find(exp.Literal)
    if literal is None:
        return None
    text = str(literal.this)
    if partition_type == "number":
        try:
            return float(text)
        except ValueError:
            return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return text if partition_type == "string" else None


@dataclass
class _Bounds:
    low: date | float | str | None = None
    high: date | float | str | None = None
    high_exclusive: bool = False

    def take_low(self, v: date | float | str) -> None:
        if self.low is None or _gt(v, self.low):
            self.low = v

    def take_high(self, v: date | float | str, exclusive: bool) -> None:
        if self.high is None or _gt(self.high, v):
            self.high, self.high_exclusive = v, exclusive


def _gt(a: date | float | str, b: date | float | str) -> bool:
    try:
        return bool(a > b)  # type: ignore[operator]
    except TypeError:
        return False


def _check_partition(
    select: exp.Select, table: exp.Table, cfg: TableConfig, max_days: int, today: date
) -> None:
    assert cfg.partition_column
    col = cfg.partition_column
    where = select.args.get("where")
    condition = where.this if where is not None else None
    example = _example_predicate(col, cfg.partition_type, today)

    mentioned = condition is not None and any(
        _is_partition_column(c, col, table) for c in condition.find_all(exp.Column)
    )
    if not mentioned:
        raise GatewayError(
            Code.PARTITION_MISSING,
            f"{cfg.name} requires a condition on partition column '{col}'",
            hint=f"Add a bounded {col} condition, e.g. WHERE {example}",
            details={"table": cfg.name, "partition_column": col},
        )

    bounds = _Bounds()
    for c in _conjuncts(condition):
        _collect_bounds(c, col, table, cfg.partition_type, bounds)

    if bounds.low is None or bounds.high is None:
        raise GatewayError(
            Code.PARTITION_UNBOUNDED,
            f"the {col} condition on {cfg.name} must have both a lower and an upper bound",
            hint=f"Use =, IN, BETWEEN or a closed range with literal values on {col}; do not wrap "
            f"{col} in functions or put it under OR. Example: WHERE {example}",
            details={"table": cfg.name, "partition_column": col},
        )

    if isinstance(bounds.low, date) and isinstance(bounds.high, date):
        days = (bounds.high - bounds.low).days + (0 if bounds.high_exclusive else 1)
        if days > max_days:
            raise GatewayError(
                Code.PARTITION_RANGE_TOO_WIDE,
                f"the {col} range on {cfg.name} covers {days} days; the maximum is {max_days}",
                hint=f"Narrow the range to at most {max_days} days, or split it into several queries.",
                details={"table": cfg.name, "days": days, "max_days": max_days},
            )


def _collect_bounds(c: exp.Expr, col: str, table: exp.Table, ptype: str, b: _Bounds) -> None:
    if isinstance(c, exp.EQ | exp.NullSafeEQ):
        for left, right in ((c.left, c.right), (c.right, c.left)):
            if _is_partition_column(left, col, table):
                v = _literal_value(right, ptype)
                if v is not None:
                    b.take_low(v)
                    b.take_high(v, exclusive=False)
        return
    if isinstance(c, exp.In) and _is_partition_column(c.this, col, table) and not c.args.get("query"):
        values = [_literal_value(e, ptype) for e in c.expressions]
        if values and all(v is not None for v in values):
            concrete = [v for v in values if v is not None]
            low, high = concrete[0], concrete[0]
            for v in concrete[1:]:
                low = v if _gt(low, v) else low
                high = v if _gt(v, high) else high
            b.take_low(low)
            b.take_high(high, exclusive=False)
        return
    if isinstance(c, exp.Between) and _is_partition_column(c.this, col, table):
        low_v = _literal_value(c.args["low"], ptype)
        high_v = _literal_value(c.args["high"], ptype)
        if low_v is not None and high_v is not None:
            b.take_low(low_v)
            b.take_high(high_v, exclusive=False)
        return
    comparisons: tuple[tuple[type[exp.Expr], str], ...] = (
        (exp.GTE, "low"),
        (exp.GT, "low"),
        (exp.LTE, "high"),
        (exp.LT, "high_x"),
    )
    flipped = {"low": "high", "high": "low", "high_x": "low"}
    for node_type, side in comparisons:
        if not isinstance(c, node_type):
            continue
        assert isinstance(c, exp.Binary)
        if _is_partition_column(c.left, col, table):
            value, which = _literal_value(c.right, ptype), side
        elif _is_partition_column(c.right, col, table):
            value, which = _literal_value(c.left, ptype), flipped[side]
            if isinstance(c, exp.GT):  # 'x' > col  ->  col < 'x'
                which = "high_x"
        else:
            return
        if value is None:
            return
        if which == "low":
            b.take_low(value)
        else:
            b.take_high(value, exclusive=(which == "high_x"))
        return


def _example_predicate(col: str, ptype: str, today: date) -> str:
    if ptype == "number":
        return f"{col} = <value>"
    start = today - timedelta(days=6)
    return f"{col} BETWEEN '{start.isoformat()}' AND '{today.isoformat()}'"


# ---------------------------------------------------------------- row limit


def _current_limit(tree: exp.Expr) -> int | None:
    node = tree.args.get("limit")
    if node is None:
        return None
    count = node.args.get("count") if isinstance(node, exp.Fetch) else node.args.get("expression")
    if isinstance(count, exp.Literal) and not count.is_string:
        try:
            return int(str(count.this))
        except ValueError:
            return None
    return -1  # non-literal limit: treat as unknown and replace


def _apply_row_limit(tree: exp.Expr, max_rows: int, notes: list[str]) -> exp.Expr:
    if not isinstance(tree, exp.Query):  # pragma: no cover - only SELECT reaches here
        return tree
    current = _current_limit(tree)
    if current is not None and 0 <= current <= max_rows:
        return tree
    # Fetch one extra row so the gateway can tell the agent that the result was truncated.
    notes.append(
        f"row limit applied: at most {max_rows} rows are returned"
        + ("" if current is None else f" (requested {current})")
    )
    return tree.limit(max_rows + 1)
