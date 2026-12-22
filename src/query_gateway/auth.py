"""OAuth 2.1 resource-server token verification (FR-1.1, D2).

`JwtTokenVerifier` implements the MCP SDK `TokenVerifier` protocol:
- `jwks` mode: verifies RS256/ES256 tokens from the company IdP using its JWKS endpoint.
- `static` mode: HS256 with a shared secret from an environment variable. Local development only.
Both modes check signature, `exp`, `iss` and `aud`.
"""

from __future__ import annotations

import logging
import os
from typing import Any

import jwt
from mcp.server.auth.provider import AccessToken

from query_gateway.config import AuthConfig

log = logging.getLogger(__name__)


class JwtTokenVerifier:
    def __init__(self, cfg: AuthConfig) -> None:
        self._cfg = cfg
        self._jwks: jwt.PyJWKClient | None = None
        self._secret: str | None = None
        if cfg.mode == "jwks":
            assert cfg.jwks_url
            self._jwks = jwt.PyJWKClient(cfg.jwks_url, cache_keys=True)
        else:
            assert cfg.static_secret_env
            secret = os.environ.get(cfg.static_secret_env, "")
            if len(secret) < 32:
                raise ValueError(
                    f"environment variable {cfg.static_secret_env} must hold a secret "
                    "of at least 32 characters"
                )
            self._secret = secret

    def decode(self, token: str) -> dict[str, Any]:
        """Verify the token and return its claims. Raises jwt.InvalidTokenError on any problem."""
        options: Any = {"require": ["exp", "iss", "aud", self._cfg.user_claim]}
        if self._jwks is not None:
            key: Any = self._jwks.get_signing_key_from_jwt(token).key
            algorithms = list(self._cfg.algorithms)
        else:
            key = self._secret
            algorithms = ["HS256"]
        claims: dict[str, Any] = jwt.decode(
            token,
            key=key,
            algorithms=algorithms,
            audience=self._cfg.audience,
            issuer=self._cfg.issuer,
            leeway=self._cfg.leeway_seconds,
            options=options,
        )
        return claims

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = self.decode(token)
        except Exception as exc:  # any failure, including JWKS fetch or key-type errors, means 401
            # Do not log the token itself.
            log.info("token rejected: %s", type(exc).__name__)
            return None
        exp = claims.get("exp")
        return AccessToken(
            token=token,
            client_id=str(claims.get("azp") or claims.get("client_id") or "unknown"),
            scopes=str(claims.get("scope", "")).split(),
            expires_at=int(exp) if isinstance(exp, int | float) else None,
            subject=str(claims.get("sub")) if claims.get("sub") is not None else None,
            claims=claims,
        )
