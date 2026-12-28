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


async def _post(client: httpx.AsyncClient, headers: dict[str, str]) -> httpx.Response:
    return await client.post(
        "/svc/svc_demo/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
        headers={"Accept": "application/json, text/event-stream", **headers},
    )


async def test_valid_token_without_role_gets_403(cfg: GatewayConfig) -> None:
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            r = await _post(client, {"Authorization": f"Bearer {_token(['g-nobody'])}"})
            assert r.status_code == 403
            assert r.json()["error_code"] == "GW_FORBIDDEN_SERVICE"
            assert r.json()["retryable"] is False
            challenge = r.headers["www-authenticate"]
            assert 'error="insufficient_scope"' in challenge and "resource_metadata=" in challenge
            # the finance group belongs to svc_ora only
            r = await _post(client, {"Authorization": f"Bearer {_token(['g-finance'])}"})
            assert r.status_code == 403
            # a member of the service still gets through
            r = await _post(client, {"Authorization": f"Bearer {_token(['g-viewer'])}"})
            assert r.status_code == 200


async def test_missing_or_bad_token_still_gets_401(cfg: GatewayConfig) -> None:
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    expired = jwt.encode(
        {
            "sub": "a",
            "groups": ["g-nobody"],
            "aud": "query-gateway",
            "iss": "http://issuer.test",
            "exp": int(time.time()) - 3600,
        },
        SECRET,
        algorithm="HS256",
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            for headers in (
                {},
                {"Authorization": "Bearer "},
                {"Authorization": "Basic abc"},
                {"Authorization": f"Bearer {expired}"},
                {"Authorization": "Bearer not.a.jwt"},
            ):
                r = await _post(client, headers)
                assert r.status_code == 401, headers


async def test_metrics_endpoint_only_when_enabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_JWT_SECRET", SECRET)
    monkeypatch.setenv("GATEWAY_CURSOR_SECRET", "c" * 40)
    logs = {"audit_path": str(tmp_path / "a.jsonl"), "query_log_path": str(tmp_path / "q.jsonl")}
    for enabled, status in ((False, 404), (True, 200)):
        cfg = make_config(logging=logs, server={"metrics_enabled": enabled})
        app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
                await _rpc(
                    client, _token(["g-viewer"]), "tools/call", {"name": "list_schemas", "arguments": {}}
                )
                r = await client.get("/metrics")
                assert r.status_code == status
                if enabled:
                    assert 'tool="list_schemas",verdict="ok"' in r.text
                    assert "alice" not in r.text


def _token_with(groups: list[str], exp_offset: int) -> str:
    claims = {
        "sub": "alice",
        "groups": groups,
        "iss": "http://issuer.test",
        "aud": "query-gateway",
        "exp": int(time.time()) + exp_offset,
    }
    return jwt.encode(claims, SECRET, algorithm="HS256")


async def test_admission_agrees_with_sdk_on_what_is_a_valid_token(cfg: GatewayConfig) -> None:
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    nobody_recently_expired = _token_with(["g-nobody"], -10)  # inside the verifier leeway, but expired
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            r = await _post(client, {"Authorization": f"Bearer {nobody_recently_expired}"})
            assert r.status_code == 401  # the client must refresh, not give up
            r = await _post(client, {"Authorization": f"Bearer  {_token(['g-nobody'])}"})  # two spaces
            assert r.status_code == 401
            # duplicate headers: both layers use the first one
            r = await client.post(
                "/svc/svc_demo/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                headers=[
                    ("Accept", "application/json, text/event-stream"),
                    ("Authorization", "Bearer bad"),
                    ("Authorization", f"Bearer {_token(['g-nobody'])}"),
                ],
            )
            assert r.status_code == 401


async def test_403_is_audited_and_counted(cfg: GatewayConfig) -> None:
    import json

    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            tok = _token(["g-nobody"])
            r = await _post(client, {"Authorization": f"Bearer {tok}"})
            assert r.status_code == 403
    lines = Path(cfg.logging.audit_path).read_text().splitlines()
    rec = json.loads(lines[-1])
    assert rec["tool"] == "<http>" and rec["error_code"] == "GW_FORBIDDEN_SERVICE"
    assert rec["user"] == "alice" and rec["groups"] == ["g-nobody"]
    assert tok not in "\n".join(lines)


async def test_token_is_verified_once_per_request(
    cfg: GatewayConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from query_gateway.auth import JwtTokenVerifier

    calls: list[str] = []
    original = JwtTokenVerifier._verify

    def counting(self: JwtTokenVerifier, token: str):  # type: ignore[no-untyped-def]
        calls.append(token)
        return original(self, token)

    monkeypatch.setattr(JwtTokenVerifier, "_verify", counting)
    app = build_app(cfg, backends={"svc_demo": demo_backend(), "svc_ora": demo_backend()})
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            await _rpc(client, _token(["g-viewer"]), "tools/list", {})
            assert len(calls) == 1
            calls.clear()
            r = await _post(client, {"Authorization": "Bearer not.a.jwt"})
            assert r.status_code == 401 and len(calls) == 1
