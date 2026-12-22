"""Service admission, role resolution and operation/table permissions (FR-2).

The gateway decides which tools and operations a user may use. Row- and column-level access
is decided by the database through per-user delegation (D4), not here.
"""

from __future__ import annotations

from dataclasses import dataclass

from query_gateway.config import Limits, Operation, RoleConfig, ServiceConfig
from query_gateway.errors import Code, GatewayError
from query_gateway.identity import Identity

READ_TOOLS: tuple[str, ...] = (
    "get_my_permissions",
    "list_schemas",
    "list_tables",
    "describe_table",
    "validate_query",
    "run_query",
    "fetch_page",
)
# Write tools arrive in P3 (propose_change / execute_change); listed here so filtering is in place.
WRITE_TOOLS: tuple[str, ...] = ("propose_change", "execute_change")
WRITE_OPERATIONS = frozenset(
    {Operation.INSERT, Operation.UPDATE, Operation.DELETE, Operation.MERGE, Operation.DDL}
)


@dataclass(frozen=True)
class Access:
    """Resolved access of one identity on one service."""

    service: ServiceConfig
    role: RoleConfig
    limits: Limits

    def allows_operation(self, op: Operation) -> bool:
        return op in self.role.operations

    def allowed_table_keys(self) -> list[str]:
        return [t.key for t in self.service.tables if self.role.allows_table(t.key)]

    def require_operation(self, op: Operation) -> None:
        if not self.allows_operation(op):
            allowed = ", ".join(o.value for o in self.role.operations)
            raise GatewayError(
                Code.OPERATION_DENIED,
                f"role '{self.role.name}' may not run {op.value} statements",
                hint=f"Allowed operations: {allowed}. Tell the user this request needs a permission "
                "they do not have; do not try to rewrite it as another operation.",
            )

    def require_table(self, table_key: str) -> None:
        if self.service.table(table_key) is None or not self.role.allows_table(table_key):
            raise GatewayError(
                Code.TABLE_NOT_ALLOWED,
                f"table '{table_key}' is not available to role '{self.role.name}'",
                hint="Use list_tables to see the tables you can query.",
                details={"table": table_key},
            )


def resolve_access(identity: Identity, service: ServiceConfig, base_limits: Limits) -> Access:
    """Pick the first role (in config order) whose groups intersect the user's groups."""
    for role in service.roles:
        if identity.groups.intersection(role.groups):
            return Access(service=service, role=role, limits=role.limits.apply(base_limits))
    raise GatewayError(
        Code.FORBIDDEN_SERVICE,
        f"user is not allowed to use service '{service.name}'",
        hint="Tell the user they have no access to this service.",
    )


def visible_tools(role: RoleConfig) -> list[str]:
    tools = list(READ_TOOLS)
    if WRITE_OPERATIONS.intersection(role.operations):
        tools.extend(WRITE_TOOLS)
    return tools
