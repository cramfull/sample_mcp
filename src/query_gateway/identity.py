"""Who is calling. Built only from verified token claims and trusted request metadata (FR-1.2)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from query_gateway.errors import Code, GatewayError


@dataclass(frozen=True)
class Identity:
    user: str
    groups: frozenset[str]
    chat_id: str

    @classmethod
    def from_claims(
        cls,
        claims: Mapping[str, Any],
        *,
        user_claim: str,
        groups_claim: str,
        chat_id: str,
    ) -> Identity:
        user = claims.get(user_claim)
        if not isinstance(user, str) or not user:
            raise GatewayError(Code.UNAUTHENTICATED, f"token has no usable '{user_claim}' claim")
        raw_groups = claims.get(groups_claim, [])
        if isinstance(raw_groups, str):
            raw_groups = [raw_groups]
        if not isinstance(raw_groups, list | tuple):
            raise GatewayError(Code.UNAUTHENTICATED, f"token claim '{groups_claim}' is not a list")
        groups = frozenset(str(g) for g in raw_groups)
        return cls(user=user, groups=groups, chat_id=chat_id or "no-chat")
