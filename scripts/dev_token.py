"""Issue a local development token for auth.mode=static. Never use in shared environments.

Usage: GATEWAY_DEV_JWT_SECRET=... uv run python scripts/dev_token.py --user alice --groups svc-demo-analyst
"""

from __future__ import annotations

import argparse
import os
import time

import jwt


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--user", required=True)
    p.add_argument("--groups", default="", help="comma-separated groups")
    p.add_argument("--issuer", default="http://127.0.0.1:8000/dev-issuer")
    p.add_argument("--audience", default="query-gateway")
    p.add_argument("--ttl", type=int, default=3600)
    p.add_argument("--secret-env", default="GATEWAY_DEV_JWT_SECRET")
    a = p.parse_args()
    secret = os.environ.get(a.secret_env, "")
    if len(secret) < 32:
        raise SystemExit(f"set {a.secret_env} to at least 32 characters")
    now = int(time.time())
    claims = {
        "sub": a.user,
        "groups": [g for g in a.groups.split(",") if g],
        "iss": a.issuer,
        "aud": a.audience,
        "iat": now,
        "exp": now + a.ttl,
    }
    print(jwt.encode(claims, secret, algorithm="HS256"))


if __name__ == "__main__":
    main()
