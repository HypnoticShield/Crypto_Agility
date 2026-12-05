"""
Telemetry (M8).

`TelemetryProvider` is the interface the orchestrator uses to measure a service.
`PrometheusTelemetry` implements it with PromQL queries over the HTTP API of Prometheus.

What we measure for a service X over a window:
- requests that reached X from its callers, and requests X made to its dependencies;
- how many of those failed (connection/TLS errors or 5xx);
- TLS handshake failures (tls_handshake_failures_total) to or from X;
- p95 latency of X's /api endpoint.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional, Protocol

import httpx
from pydantic import BaseModel

from crypto_agility.config import settings

logger = logging.getLogger(__name__)


class TelemetrySample(BaseModel):
    service: str
    window_seconds: int
    requests: float = 0.0
    failures: float = 0.0
    handshake_failures: float = 0.0
    p95_latency_ms: Optional[float] = None

    @property
    def error_rate(self) -> Optional[float]:
        if self.requests <= 0:
            return None
        return min(self.failures / self.requests, 1.0)

    def as_dict(self) -> dict:
        data = self.model_dump()
        data["error_rate"] = self.error_rate
        return data


class TelemetryProvider(Protocol):
    async def available(self) -> bool: ...
    async def capture(self, service: str, window_seconds: int) -> TelemetrySample: ...
    async def wait(self, seconds: int) -> None: ...


class PrometheusTelemetry:
    """Reads workload metrics from Prometheus using instant PromQL queries."""

    def __init__(self, base_url: Optional[str] = None, timeout: float = 5.0, transport: Optional[httpx.BaseTransport] = None):
        self.base_url = (base_url or settings.PROMETHEUS_URL).rstrip("/")
        self.timeout = timeout
        self.transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(base_url=self.base_url, timeout=self.timeout, transport=self.transport)

    def query_scalar(self, promql: str) -> float:
        """Runs an instant query and sums the returned vector (empty vector -> 0)."""
        with self._client() as client:
            resp = client.get("/api/v1/query", params={"query": promql})
            resp.raise_for_status()
            payload = resp.json()
        if payload.get("status") != "success":
            raise RuntimeError(f"Prometheus query failed: {payload}")
        total = 0.0
        for item in payload["data"].get("result", []):
            value = float(item["value"][1])
            if value == value:  # skip NaN (e.g. histogram_quantile with no data)
                total += value
        return total

    @staticmethod
    def queries(service: str, window: int) -> dict:
        w = f"{window}s"
        tgt = f'target_service=~"{service}([.:].*)?"'
        own = f'service="{service}"'
        return {
            "incoming_total": f"sum(increase(downstream_requests_total{{{tgt}}}[{w}]))",
            "incoming_failed": f'sum(increase(downstream_requests_total{{{tgt},status!="success"}}[{w}]))',
            "outgoing_total": f"sum(increase(downstream_requests_total{{{own}}}[{w}]))",
            "outgoing_failed": f'sum(increase(downstream_requests_total{{{own},status!="success"}}[{w}]))',
            "api_total": f'sum(increase(http_requests_total{{{own},endpoint="/api"}}[{w}]))',
            "api_5xx": f'sum(increase(http_requests_total{{{own},endpoint="/api",status_code=~"5.."}}[{w}]))',
            "handshake_failures": (
                f"sum(increase(tls_handshake_failures_total{{{tgt}}}[{w}])) "
                f"+ sum(increase(tls_handshake_failures_total{{{own}}}[{w}]))"
            ),
            "p95_seconds": (
                "histogram_quantile(0.95, sum by (le) "
                f'(rate(http_request_duration_seconds_bucket{{{own},endpoint="/api"}}[{w}])))'
            ),
        }

    async def available(self) -> bool:
        try:
            await asyncio.to_thread(self.query_scalar, "vector(1)")
            return True
        except Exception as exc:
            logger.warning(f"Prometheus not reachable at {self.base_url}: {exc}")
            return False

    async def capture(self, service: str, window_seconds: int) -> TelemetrySample:
        q = self.queries(service, window_seconds)
        values = {}
        for key, promql in q.items():
            try:
                values[key] = await asyncio.to_thread(self.query_scalar, promql)
            except Exception as exc:
                logger.warning(f"Query {key} failed: {exc}")
                values[key] = 0.0
        requests = values["incoming_total"] + values["outgoing_total"] + values["api_total"]
        failures = values["incoming_failed"] + values["outgoing_failed"] + values["api_5xx"]
        p95 = values["p95_seconds"] * 1000 if values["p95_seconds"] > 0 else None
        return TelemetrySample(
            service=service,
            window_seconds=window_seconds,
            requests=requests,
            failures=failures,
            handshake_failures=values["handshake_failures"],
            p95_latency_ms=p95,
        )

    async def wait(self, seconds: int) -> None:
        await asyncio.sleep(seconds)
