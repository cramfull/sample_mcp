"""HTTP-level checks of the assembled app (no network, no real IdP)."""

from __future__ import annotations

import time
from pathlib import Path

import httpx
import jwt
import pytest

from query_gateway.config import GatewayConfig
from query_gateway.server import build_app
from tests.conftest import demo_backend, make_config

SECRET = "s" * 40


@pytest.fixture
def cfg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> GatewayConfig:
    monkeypatch.setenv("TEST_JWT_SECRET", SECRET)
    monkeypatch.setenv("GATEWAY_CURSOR_SECRET", "c" * 40)
    return make_config(
        logging={"audit_path": str(tmp_path / "a.jsonl"), "query_log_path": str(tmp_path / "q.jsonl")}
    )


def test_missing_cursor_secret(cfg: GatewayConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GATEWAY_CURSOR_SECRET")
    with pytest.raises(ValueError):
        build_app(cfg)


async def test_unauthenticated_request_gets_401_with_metadata_hint(cfg: GatewayConfig) -> None:
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post("/svc/svc_demo/mcp", json={})
        assert r.status_code == 401
        assert "resource_metadata" in r.headers.get("www-authenticate", "")
        meta = await client.get("/.well-known/oauth-protected-resource/svc/svc_demo/mcp")
        assert meta.status_code == 200
        assert meta.json()["resource"].endswith("/svc/svc_demo/mcp")


async def test_bad_token_rejected(cfg: GatewayConfig) -> None:
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    bad = jwt.encode(
        {"sub": "a", "aud": "x", "iss": "y", "exp": int(time.time()) + 60}, SECRET, algorithm="HS256"
    )
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post("/svc/svc_demo/mcp", json={}, headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401
