from __future__ import annotations

import os

from query_gateway.backends.base import Backend
from query_gateway.backends.executor import ExecutorBackend
from query_gateway.backends.fake import FakeBackend
from query_gateway.backends.trino_mcp import TrinoMcpBackend
from query_gateway.config import BackendConfig


def build_backend(cfg: BackendConfig) -> Backend:
    token = os.environ.get(cfg.token_env) if cfg.token_env else None
    if cfg.type == "fake":
        return FakeBackend.from_config(cfg.fake_data)
    if not cfg.url:
        raise ValueError(f"backend type {cfg.type!r} needs a url")
    if cfg.type == "trino_mcp":
        return TrinoMcpBackend(cfg.url, token)
    return ExecutorBackend(cfg.url, token)
