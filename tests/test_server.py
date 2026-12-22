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
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
    ) as client:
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
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
    ) as client:
        r = await client.post("/svc/svc_demo/mcp", json={}, headers={"Authorization": f"Bearer {bad}"})
        assert r.status_code == 401


def _token(groups: list[str]) -> str:
    claims = {
        "sub": "alice",
        "groups": groups,
        "iss": "http://issuer.test",
        "aud": "query-gateway",
        "exp": int(time.time()) + 300,
    }
    return jwt.encode(claims, SECRET, algorithm="HS256")


async def _rpc(
    client: httpx.AsyncClient, tok: str, method: str, params: dict[str, object], chat: str = "c1"
) -> dict:  # type: ignore[type-arg]
    import json

    r = await client.post(
        "/svc/svc_demo/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={
            "Authorization": f"Bearer {tok}",
            "Accept": "application/json, text/event-stream",
            "x-openwebui-chat-id": chat,
        },
    )
    assert r.status_code == 200, r.text
    data = next(line[5:] for line in r.text.splitlines() if line.startswith("data:"))
    return json.loads(data)  # type: ignore[no-any-return]


async def test_tools_list_and_call_round_trip(cfg: GatewayConfig) -> None:
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            listed = await _rpc(client, _token(["g-viewer"]), "tools/list", {})
            names = {t["name"] for t in listed["result"]["tools"]}
            assert names == {
                "get_my_permissions",
                "list_schemas",
                "list_tables",
                "describe_table",
                "validate_query",
                "run_query",
                "fetch_page",
            }
            nobody = await _rpc(client, _token(["g-nobody"]), "tools/list", {})
            assert nobody["result"]["tools"] == []

            called = await _rpc(
                client, _token(["g-viewer"]), "tools/call", {"name": "get_my_permissions", "arguments": {}}
            )
            assert called["result"]["structuredContent"]["role"] == "viewer"

            denied = await _rpc(
                client,
                _token(["g-viewer"]),
                "tools/call",
                {
                    "name": "run_query",
                    "arguments": {"sql": "DELETE FROM load_events WHERE dt = '2026-12-01'"},
                },
            )
            assert denied["result"]["isError"] is True
            assert "GW_OPERATION_DENIED" in denied["result"]["content"][0]["text"]

            # identity cannot be smuggled through tool arguments
            smuggled = await _rpc(
                client,
                _token(["g-viewer"]),
                "tools/call",
                {"name": "get_my_permissions", "arguments": {"user": "admin", "groups": ["g-analyst"]}},
            )
            assert smuggled["result"].get("structuredContent", {}).get("role") in (None, "viewer")


async def test_unknown_host_header_rejected(cfg: GatewayConfig) -> None:
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://evil.example") as client:
            r = await client.post(
                "/svc/svc_demo/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                headers={
                    "Authorization": f"Bearer {_token(['g-viewer'])}",
                    "Accept": "application/json, text/event-stream",
                },
            )
            assert r.status_code == 421
