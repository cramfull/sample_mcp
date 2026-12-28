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
from sqlglot.errors import ParseError, SqlglotError
from sqlglot.optimizer.scope import Scope, traverse_scope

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

_ISO_FORMATS = frozenset({"%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f"})
_DATE_FORMATS = ("%Y-%m-%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")


@dataclass
class GuardResult:
    sql: str  # the SQL to execute (LIMIT may have been added or lowered)
    operation: Operation
    tables: list[str]
    notes: list[str] = field(default_factory=list)
    # Output column positions to mask in stored samples; None means mask every column.
    masked_outputs: frozenset[int] | None = frozenset()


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

    scopes = _scopes(tree)
    tables = _referenced_tables(tree, scopes, service)
    if not tables:
        raise GatewayError(
            Code.TABLE_NOT_ALLOWED,
            "the query reads no registered table",
            hint="Query one of the tables from list_tables.",
        )
    for key in tables:
        access.require_table(key)

    for scope in scopes:
        if isinstance(scope.expression, exp.Select):
            _check_scope(scope, service, access, today)

    notes: list[str] = []
    final = _apply_row_limit(tree, access.limits.max_rows, notes)
    return GuardResult(
        sql=final.sql(dialect=service.dialect),
        operation=operation,
        tables=tables,
        notes=notes,
        masked_outputs=_masked_outputs(final, service, tables),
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


def _scopes(tree: exp.Expr) -> list[Scope]:
    """Resolve every SELECT scope, so CTE names are matched only where they are visible."""
    with_ = tree.args.get("with_") or tree.args.get("with")
    if any(w.args.get("recursive") for w in tree.find_all(exp.With)) or (
        with_ is not None and with_.args.get("recursive")
    ):
        raise GatewayError(
            Code.STATEMENT_FORBIDDEN, "recursive WITH is not allowed", hint="Remove RECURSIVE."
        )
    try:
        return list(traverse_scope(tree))
    except SqlglotError:
        raise GatewayError(
            Code.SQL_PARSE_ERROR,
            "could not resolve the tables of this query",
            hint="Simplify the query: plain FROM/JOIN of tables, subqueries and WITH are supported.",
        ) from None


def _real_sources(scope: Scope) -> list[tuple[str, exp.Table]]:
    """(alias, table) for every source of this scope that is a real table, not a CTE or subquery."""
    out: list[tuple[str, exp.Table]] = []
    for alias, source in scope.sources.items():
        if not isinstance(source, exp.Table):
            continue
        if not isinstance(source.this, exp.Identifier):
            # TABLE(query(...)), table functions: can reach anything the connector can.
            raise GatewayError(
                Code.STATEMENT_FORBIDDEN,
                f"table function '{source.sql()[:80]}' is not allowed",
                hint="Read registered tables only. UNNEST of a column is allowed.",
            )
        table_alias = source.args.get("alias")
        if isinstance(table_alias, exp.TableAlias) and table_alias.args.get("columns"):
            # t(a, b, c) renames columns by position: dt could really be another column.
            raise GatewayError(
                Code.STATEMENT_FORBIDDEN,
                "column aliases on a table (AS t(a, b, ...)) are not allowed",
                hint="Use a plain table alias (AS t) and rename columns in the SELECT list instead.",
            )
        out.append((alias.lower(), source))
    return out


def _referenced_tables(tree: exp.Expr, scopes: list[Scope], service: ServiceConfig) -> list[str]:
    keys: list[str] = []
    real_ids: set[int] = set()
    for scope in scopes:
        for _, table in _real_sources(scope):
            real_ids.add(id(table))
            key = _table_key(table, service)
            if key not in keys:
                keys.append(key)
    # Fail closed: every table node must be a resolved real table or a visible CTE reference.
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    for node in tree.find_all(exp.Table):
        if id(node) in real_ids:
            continue
        is_cte_ref = (
            isinstance(node.this, exp.Identifier)
            and not node.db
            and not node.catalog
            and node.name.lower() in cte_names
        )
        if not is_cte_ref:
            raise GatewayError(
                Code.STATEMENT_FORBIDDEN,
                f"could not resolve table reference '{node.sql()[:80]}'",
                hint="Read registered tables directly with FROM/JOIN.",
            )
    return keys


# ---------------------------------------------------------------- per-scope checks


def _check_scope(scope: Scope, service: ServiceConfig, access: Access, today: date) -> None:
    select = scope.expression
    assert isinstance(select, exp.Select)
    sources = _real_sources(scope)
    # Count only the sources this SELECT reads (earlier CTEs are visible but not selected).
    single_source = len(scope.selected_sources) == 1
    for alias, table in sources:
        cfg = service.table(_table_key(table, service))
        if cfg is None:  # pragma: no cover - rejected by require_table first
            continue
        _check_select_star(select, cfg, alias, single_source)
        if cfg.partition_column:
            max_days = cfg.max_partition_days or access.limits.max_partition_days
            _check_partition(select, alias, single_source, cfg, max_days, today)


def _check_select_star(select: exp.Select, cfg: TableConfig, alias: str, single_source: bool) -> None:
    if cfg.allow_select_star:
        return
    for projection in select.expressions:
        bare_star = isinstance(projection, exp.Star)
        qualified_star = isinstance(projection, exp.Column) and projection.is_star
        if bare_star or (qualified_star and projection.table.lower() in ("", alias)):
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


def _is_partition_column(node: exp.Expr, column: str, alias: str, single_source: bool) -> bool:
    """A column counts only if it is qualified by this table's alias, or unqualified with one source."""
    if not isinstance(node, exp.Column) or node.name.lower() != column.lower():
        return False
    qualifier = node.table.lower()
    return qualifier == alias or (qualifier == "" and single_source)


def _literal_value(node: exp.Expr, partition_type: str) -> date | float | str | None:
    """Value of an allowed constant form, else None (treated as no bound).

    Allowed: 'x', 123, DATE 'x' / CAST('x' AS DATE|TIMESTAMP), TO_DATE('x', 'fmt').
    Anything else (arithmetic, INTERVAL, date_add, nested functions) is rejected on purpose:
    the guard cannot compute it, so it cannot prove the range is narrow.
    """
    literal: exp.Expr | None = None
    if isinstance(node, exp.Literal):
        literal = node
    elif isinstance(node, exp.Cast) and isinstance(node.this, exp.Literal):
        if node.to.this in (exp.DataType.Type.DATE, exp.DataType.Type.TIMESTAMP, exp.DataType.Type.DATETIME):
            literal = node.this
    elif isinstance(node, exp.DateStrToDate) and isinstance(node.this, exp.Literal):
        literal = node.this  # Oracle DATE '...'
    elif isinstance(node, exp.StrToDate | exp.StrToTime | exp.TsOrDsToDate) and isinstance(
        node.this, exp.Literal
    ):
        # TO_DATE / TIMESTAMP '...' / date_parse: only with an ISO format, or the guard would
        # read '2026-01-02' with 'YYYY-DD-MM' as one day while the engine reads a month.
        fmt = node.args.get("format")
        if fmt is None or (isinstance(fmt, exp.Literal) and str(fmt.this) in _ISO_FORMATS):
            literal = node.this
    if not isinstance(literal, exp.Literal):
        return None
    text = str(literal.this)
    if partition_type == "number":
        if literal.is_string:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    if not literal.is_string:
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
    select: exp.Select,
    alias: str,
    single: bool,
    cfg: TableConfig,
    max_days: int,
    today: date,
) -> None:
    assert cfg.partition_column
    col = cfg.partition_column
    where = select.args.get("where")
    condition = where.this if where is not None else None
    ref = col if single else f"{alias}.{col}"
    example = _example_predicate(ref, cfg.partition_type, today)

    mentioned = condition is not None and any(
        _is_partition_column(c, col, alias, single) for c in condition.find_all(exp.Column)
    )
    if not mentioned:
        raise GatewayError(
            Code.PARTITION_MISSING,
            f"{cfg.name} requires a condition on partition column '{col}'",
            hint=f"Add a bounded {ref} condition to the WHERE clause of the same SELECT that reads "
            f"{cfg.name} (not in JOIN ON, not outside a subquery), "
            f"e.g. WHERE {example}"
            + ("" if single else f" (qualify it with the alias '{alias}' when joining)"),
            details={"table": cfg.name, "partition_column": col},
        )

    bounds = _Bounds()
    for c in _conjuncts(condition):
        _collect_bounds(c, col, alias, single, cfg.partition_type, bounds)

    if bounds.low is None or bounds.high is None:
        raise GatewayError(
            Code.PARTITION_UNBOUNDED,
            f"the {col} condition on {cfg.name} must have both a lower and an upper bound",
            hint=f"Use =, IN, BETWEEN or a closed range with literal values on {col}; do not wrap "
            f"{col} in functions, compute dates in SQL, or use OR (use IN for several values). "
            f"Example: WHERE {example}",
            details={"table": cfg.name, "partition_column": col},
        )

    if type(bounds.low) is not type(bounds.high) or (
        cfg.partition_type == "string" and not isinstance(bounds.low, date) and bounds.low != bounds.high
    ):
        # A range of arbitrary strings ('0'..'9') or mixed types cannot be proven narrow.
        raise GatewayError(
            Code.PARTITION_UNBOUNDED,
            f"the {col} range on {cfg.name} cannot be checked",
            hint=f"Use = or IN with exact {col} values, or a date range like WHERE {example}",
            details={"table": cfg.name, "partition_column": col},
        )

    if _gt(bounds.low, bounds.high):
        raise GatewayError(
            Code.PARTITION_UNBOUNDED,
            f"the {col} lower bound is after the upper bound",
            hint=f"Swap the bounds. Example: WHERE {example}",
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


def _collect_bounds(c: exp.Expr, col: str, alias: str, single: bool, ptype: str, b: _Bounds) -> None:
    if isinstance(c, exp.EQ | exp.NullSafeEQ):
        for left, right in ((c.left, c.right), (c.right, c.left)):
            if _is_partition_column(left, col, alias, single):
                v = _literal_value(right, ptype)
                if v is not None:
                    b.take_low(v)
                    b.take_high(v, exclusive=False)
        return
    if isinstance(c, exp.In) and _is_partition_column(c.this, col, alias, single) and not c.args.get("query"):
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
    if isinstance(c, exp.Between) and _is_partition_column(c.this, col, alias, single):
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
        if _is_partition_column(c.left, col, alias, single):
            value, which = _literal_value(c.right, ptype), side
        elif _is_partition_column(c.right, col, alias, single):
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
    if ptype == "date":
        # DATE literals work the same in Trino and Oracle (no NLS-dependent string conversion).
        return f"{col} BETWEEN DATE '{start.isoformat()}' AND DATE '{today.isoformat()}'"
    return f"{col} BETWEEN '{start.isoformat()}' AND '{today.isoformat()}'"


# ---------------------------------------------------------------- sensitive columns


def _masked_outputs(tree: exp.Expr, service: ServiceConfig, tables: list[str]) -> frozenset[int] | None:
    """Output positions derived from sensitive columns. None = cannot tell, mask everything."""
    sensitive: set[str] = set()
    for key in tables:
        cfg = service.table(key)
        if cfg is not None:
            sensitive.update(c.lower() for c in cfg.sensitive_columns)
    if not sensitive:
        return frozenset()
    if not isinstance(tree, exp.Select):
        return None if _mentions(tree, sensitive) else frozenset()
    masked: set[int] = set()
    in_projection: set[int] = set()
    for i, projection in enumerate(tree.expressions):
        if isinstance(projection, exp.Star) or (isinstance(projection, exp.Column) and projection.is_star):
            return None
        for col in projection.find_all(exp.Column):
            in_projection.add(id(col))
            if col.name.lower() in sensitive:
                masked.add(i)
    for col in tree.find_all(exp.Column):
        if id(col) not in in_projection and col.name.lower() in sensitive:
            return None  # used in a subquery, CTE or condition: an alias could carry it out
    if any(not isinstance(n.parent, exp.Count) for n in tree.find_all(exp.Star)):
        return None
    return frozenset(masked)


def _mentions(tree: exp.Expr, names: set[str]) -> bool:
    return any(c.name.lower() in names for c in tree.find_all(exp.Column)) or tree.find(exp.Star) is not None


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
