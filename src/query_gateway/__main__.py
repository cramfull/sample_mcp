"""Run the gateway: `uv run python -m query_gateway --config config/example.yaml`."""

from __future__ import annotations

import argparse
import logging

import uvicorn

from query_gateway.config import load_config
from query_gateway.server import build_app


def main() -> None:
    parser = argparse.ArgumentParser(prog="query_gateway")
    parser.add_argument("--config", required=True, help="path to the gateway YAML config")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config(args.config)
    uvicorn.run(build_app(cfg), host=cfg.server.host, port=cfg.server.port)


if __name__ == "__main__":
    main()
