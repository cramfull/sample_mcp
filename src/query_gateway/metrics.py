"""Operational metrics in Prometheus text format, without a client library (FR-10.2).

Labels are limited to service, tool, verdict and error code: never user names, SQL or values.
Every label value comes from configuration or the code list, so the number of series is bounded.
"""

from __future__ import annotations

import threading
from collections import defaultdict

_Labels = tuple[tuple[str, str], ...]


class Metrics:
    def __init__(self, known_services: frozenset[str] = frozenset()) -> None:
        self._known = known_services
        self._lock = threading.Lock()
        self._calls: dict[_Labels, int] = defaultdict(int)
        self._tool_latency: dict[_Labels, tuple[float, int]] = {}
        self._backend_latency: dict[_Labels, tuple[float, int]] = {}

    def _service(self, name: str) -> str:
        # The service name comes from the request path: collapse unknown names into one series.
        return name if name in self._known else "unknown"

    def record_call(
        self, service: str, tool: str, verdict: str, error_code: str | None, seconds: float
    ) -> None:
        svc = self._service(service)
        labels = (("service", svc), ("tool", tool), ("verdict", verdict), ("error_code", error_code or ""))
        with self._lock:
            self._calls[labels] += 1
            _add(self._tool_latency, (("service", svc), ("tool", tool)), seconds)

    def record_backend(self, service: str, seconds: float) -> None:
        with self._lock:
            _add(self._backend_latency, (("service", self._service(service)),), seconds)

    def render(self) -> str:
        with self._lock:
            out = [
                "# HELP gateway_tool_calls_total Tool calls by service, tool, verdict and error code.",
                "# TYPE gateway_tool_calls_total counter",
            ]
            out += [f"gateway_tool_calls_total{_fmt(k)} {v}" for k, v in sorted(self._calls.items())]
            out += _summary("gateway_tool_latency_seconds", "Tool call latency.", self._tool_latency)
            out += _summary(
                "gateway_backend_latency_seconds", "Backend query latency.", self._backend_latency
            )
        return "\n".join(out) + "\n"


def _add(store: dict[_Labels, tuple[float, int]], labels: _Labels, seconds: float) -> None:
    total, count = store.get(labels, (0.0, 0))
    store[labels] = (total + seconds, count + 1)


def _summary(name: str, help_text: str, store: dict[_Labels, tuple[float, int]]) -> list[str]:
    out = [f"# HELP {name} {help_text}", f"# TYPE {name} summary"]
    for labels, (total, count) in sorted(store.items()):
        out.append(f"{name}_sum{_fmt(labels)} {total:.6f}")
        out.append(f"{name}_count{_fmt(labels)} {count}")
    return out


def _fmt(labels: _Labels) -> str:
    def esc(v: str) -> str:
        return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    return "{" + ",".join(f'{k}="{esc(v)}"' for k, v in labels) + "}"
