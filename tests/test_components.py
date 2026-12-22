from __future__ import annotations

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest

from query_gateway.audit import JsonlSink, QueryLogRecord, build_query_log
from query_gateway.auth import JwtTokenVerifier
from query_gateway.config import AuthConfig, LogLevel
from query_gateway.errors import Code, GatewayError
from query_gateway.errors_map import map_backend_error
from query_gateway.identity import Identity
from query_gateway.results import CursorCodec, ResultCache, StoredResult, to_csv
from query_gateway.state import InMemoryChatStateStore

SECRET = "s" * 40


@pytest.fixture
def verifier(monkeypatch: pytest.MonkeyPatch) -> JwtTokenVerifier:
    monkeypatch.setenv("TEST_JWT_SECRET", SECRET)
    cfg = AuthConfig(
        mode="static",
        static_secret_env="TEST_JWT_SECRET",
        issuer="http://issuer.test",
        audience="query-gateway",
    )
    return JwtTokenVerifier(cfg)


def token(**overrides: object) -> str:
    now = int(time.time())
    claims: dict[str, object] = {
        "sub": "alice",
        "groups": ["g-analyst"],
        "iss": "http://issuer.test",
        "aud": "query-gateway",
        "exp": now + 300,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, SECRET, algorithm="HS256")


# --- auth -----------------------------------------------------------------------


async def test_valid_token(verifier: JwtTokenVerifier) -> None:
    at = await verifier.verify_token(token())
    assert at is not None and at.claims is not None and at.claims["sub"] == "alice"


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "other"},
        {"iss": "http://evil.test"},
        {"exp": int(time.time()) - 3600},
        {"sub": None},
        {"exp": None},
    ],
)
async def test_rejected_tokens(verifier: JwtTokenVerifier, overrides: dict[str, object]) -> None:
    assert await verifier.verify_token(token(**overrides)) is None


async def test_wrong_signature(verifier: JwtTokenVerifier) -> None:
    forged = jwt.encode(
        {"sub": "alice", "aud": "query-gateway", "iss": "http://issuer.test", "exp": int(time.time()) + 60},
        "x" * 40,
        algorithm="HS256",
    )
    assert await verifier.verify_token(forged) is None


async def test_alg_none_rejected(verifier: JwtTokenVerifier) -> None:
    unsigned = jwt.encode(
        {"sub": "alice", "aud": "query-gateway", "iss": "http://issuer.test", "exp": int(time.time()) + 60},
        key=None,
        algorithm="none",
    )
    assert await verifier.verify_token(unsigned) is None


def test_short_static_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_JWT_SECRET", "short")
    with pytest.raises(ValueError):
        JwtTokenVerifier(
            AuthConfig(mode="static", static_secret_env="TEST_JWT_SECRET", issuer="http://i", audience="a")
        )


def test_identity_from_claims() -> None:
    ident = Identity.from_claims(
        {"sub": "bob", "groups": "g1"}, user_claim="sub", groups_claim="groups", chat_id=""
    )
    assert ident.groups == frozenset({"g1"}) and ident.chat_id == "no-chat"
    with pytest.raises(GatewayError) as info:
        Identity.from_claims({"groups": []}, user_claim="sub", groups_claim="groups", chat_id="c")
    assert info.value.code is Code.UNAUTHENTICATED


# --- results --------------------------------------------------------------------


def test_csv_handles_none_and_quotes() -> None:
    assert to_csv(["a", "b"], [[None, 'x,"y"']]) == 'a,b\n,"x,""y"""\n'


def test_cursor_roundtrip_and_expiry() -> None:
    now = [1000.0]
    codec = CursorCodec(SECRET.encode(), clock=lambda: now[0])
    c = codec.encode(qid="q1", offset=100, user="u", chat_id="c", service="s", role="r", ttl_seconds=60)
    assert codec.decode(c, user="u", chat_id="c", service="s", role="r") == ("q1", 100)
    with pytest.raises(GatewayError):
        codec.decode(c, user="u", chat_id="other", service="s", role="r")
    now[0] += 61
    with pytest.raises(GatewayError):
        codec.decode(c, user="u", chat_id="c", service="s", role="r")
    with pytest.raises(GatewayError):
        codec.decode("garbage", user="u", chat_id="c", service="s", role="r")


def test_cursor_secret_length() -> None:
    with pytest.raises(ValueError):
        CursorCodec(b"short")


def test_result_cache_expiry_and_capacity() -> None:
    now = [0.0]
    cache = ResultCache(ttl_seconds=10, max_entries=2, clock=lambda: now[0])
    r = StoredResult(columns=["a"], rows=[[1]], total=1, truncated=False)
    q1 = cache.put(r)
    q2 = cache.put(r)
    q3 = cache.put(r)  # evicts the oldest
    assert cache.get(q1) is None and cache.get(q2) is r and cache.get(q3) is r
    now[0] = 11
    assert cache.get(q3) is None


# --- state ----------------------------------------------------------------------


def test_state_ttl() -> None:
    now = [0.0]
    s = InMemoryChatStateStore(clock=lambda: now[0])
    s.mark_described("u", "c", "t", ttl_seconds=5)
    assert s.undescribed("u", "c", ["t", "x"]) == ["x"]
    assert s.record_failure("u", "c", ttl_seconds=5) == 1
    assert s.record_failure("u", "c", ttl_seconds=5) == 2
    now[0] = 6
    assert s.undescribed("u", "c", ["t"]) == ["t"]
    assert s.failures("u", "c") == 0
    assert s.record_failure("u", "c", ttl_seconds=5) == 1


# --- errors_map -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("message", "code"),
    [
        (
            "Filter required on iceberg.demo.load_events for at least one partition column: dt",
            Code.PARTITION_MISSING,
        ),
        ("ORA-41900: missing DELETE privilege on table", Code.DB_PERMISSION_DENIED),
        ("ORA-01031: insufficient privileges", Code.DB_PERMISSION_DENIED),
        ("Query exceeded maximum time limit of 60.00s", Code.QUERY_TIMEOUT),
        ('ORA-00904: "FOO": invalid identifier', Code.DB_SYNTAX_ERROR),
        ("something odd happened", Code.DB_ERROR),
    ],
)
def test_error_mapping(message: str, code: Code) -> None:
    assert map_backend_error(message).code is code


def test_backend_unavailable_when_not_from_db() -> None:
    err = map_backend_error("connection refused", from_db=False)
    assert err.code is Code.BACKEND_UNAVAILABLE and err.source.value == "backend"


# --- audit ----------------------------------------------------------------------


def test_query_log_levels() -> None:
    base = {
        "ts": "t",
        "user": "u",
        "service": "s",
        "role": "r",
        "chat_id": "c",
        "tool": "run_query",
        "verdict": "ok",
    }
    assert build_query_log(level=LogLevel.OFF, base=base, sql="x") is None
    meta = build_query_log(level=LogLevel.METADATA, base=base, sql="x")
    assert meta is not None and meta.sql is None
    query = build_query_log(level=LogLevel.QUERY, base=base, sql="x", columns=["a"], rows=[[1]])
    assert query is not None and query.sql == "x" and query.result_sample is None


def test_jsonl_purge(tmp_path: Path) -> None:
    sink = JsonlSink(tmp_path / "q.jsonl")
    old = (datetime.now(UTC) - timedelta(days=200)).isoformat()
    new = datetime.now(UTC).isoformat()
    for ts in (old, new):
        sink.write(
            QueryLogRecord(
                ts=ts,
                user="u",
                service="s",
                role="r",
                chat_id="c",
                level="query",
                tool="run_query",
                verdict="ok",
            )
        )
    removed = sink.purge_older_than(datetime.now(UTC) - timedelta(days=183))
    lines = (tmp_path / "q.jsonl").read_text().splitlines()
    assert removed == 1 and len(lines) == 1 and json.loads(lines[0])["ts"] == new


# --- example config and dev token script -------------------------------------------

ROOT = Path(__file__).resolve().parents[1]


def test_example_config_loads() -> None:
    from query_gateway.config import load_config

    cfg = load_config(ROOT / "config" / "example.yaml")
    svc = cfg.service("svc_demo")
    assert svc is not None and {r.name for r in svc.roles} == {"analyst", "viewer"}


async def test_dev_token_passes_verifier(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import sys

    from query_gateway.config import load_config

    monkeypatch.setenv("GATEWAY_DEV_JWT_SECRET", SECRET)
    out = subprocess.run(  # noqa: S603 - fixed local script
        [
            sys.executable,
            str(ROOT / "scripts" / "dev_token.py"),
            "--user",
            "alice",
            "--groups",
            "svc-demo-analyst",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    cfg = load_config(ROOT / "config" / "example.yaml")
    at = await JwtTokenVerifier(cfg.auth).verify_token(out.stdout.strip())
    assert at is not None and at.claims is not None and at.claims["groups"] == ["svc-demo-analyst"]


def test_jwks_mode_rejects_symmetric_algorithms() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AuthConfig(
            mode="jwks", jwks_url="http://i/jwks", issuer="http://i", audience="a", algorithms=("HS256",)
        )
    AuthConfig(mode="jwks", jwks_url="http://i/jwks", issuer="http://i", audience="a")


async def test_unexpected_decode_error_is_rejection(verifier: JwtTokenVerifier) -> None:
    def boom(token: str) -> dict[str, object]:
        raise TypeError("key type mismatch")

    verifier.decode = boom  # type: ignore[method-assign]
    assert await verifier.verify_token(token()) is None


def test_backend_error_hides_raw_text() -> None:
    err = map_backend_error("connection refused backend.internal:8080", from_db=False)
    assert err.db_error is None and "internal" not in err.to_json()
