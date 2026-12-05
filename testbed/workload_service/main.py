"""
Workload Service Application for Crypto-Agility Testbed.

Supports TLS profiles:
- LEGACY (TLS 1.2 only)
- HYBRID_CAPABLE (TLS 1.2 & TLS 1.3)
- MIGRATED (TLS 1.3 only)

Exposes:
- /health: Health & crypto profile metadata
- /api: Main API performing chained downstream calls
- /metrics: Prometheus metrics endpoint
"""

import os
import ssl
import time
import random
import asyncio
import logging
from typing import List, Dict, Any, Optional
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Response, Request
from prometheus_client import (
    Counter,
    Histogram,
    generate_latest,
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
)

from testbed.workload_service.profiles import (
    get_profile,
    create_client_ssl_context,
    create_server_ssl_context,
    CryptoProfileType,
)

# Configuration from Environment Variables
SERVICE_NAME = os.getenv("SERVICE_NAME", "workload-service")
SERVICE_PORT = int(os.getenv("PORT", "8080"))
CRYPTO_PROFILE_NAME = os.getenv("CRYPTO_PROFILE", "LEGACY")
TLS_ENABLED = os.getenv("TLS_ENABLED", "false").lower() == "true"
CA_CERT_PATH = os.getenv("CA_CERT_PATH", "testbed/certs/ca.crt")
DOWNSTREAM_URLS_RAW = os.getenv("DOWNSTREAM_URLS", "")
# Test-only failure injection (M9 demo): none | error | latency
FAULT_MODE = os.getenv("FAULT_MODE", "none").lower()
FAULT_LATENCY_MS = int(os.getenv("FAULT_LATENCY_MS", "800"))
# If > 0, the service calls its own /api in the background to generate steady traffic
TRAFFIC_INTERVAL_SECONDS = float(os.getenv("TRAFFIC_INTERVAL_SECONDS", "0"))

# Load crypto profile definition
crypto_profile = get_profile(CRYPTO_PROFILE_NAME)

# Parse comma-separated downstream URLs
DOWNSTREAM_URLS: List[str] = [
    url.strip() for url in DOWNSTREAM_URLS_RAW.split(",") if url.strip()
]

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format=f"%(asctime)s [{SERVICE_NAME}] [%(levelname)s]: %(message)s",
)
logger = logging.getLogger(SERVICE_NAME)

# Prometheus Metrics
REGISTRY = CollectorRegistry(auto_describe=True)

REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total HTTP requests received",
    ["method", "endpoint", "status_code"],
    registry=REGISTRY,
)

REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency in seconds",
    ["endpoint"],
    registry=REGISTRY,
)

DOWNSTREAM_REQUEST_COUNT = Counter(
    "downstream_requests_total",
    "Total downstream HTTP requests issued",
    ["target_service", "status", "crypto_profile"],
    registry=REGISTRY,
)

TLS_HANDSHAKE_FAILURES = Counter(
    "tls_handshake_failures_total",
    "Total TLS handshake and crypto negotiation failures",
    ["target_service", "reason"],
    registry=REGISTRY,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        f"Starting {SERVICE_NAME} on port {SERVICE_PORT} [Profile: {crypto_profile.profile_type.value}, TLS: {TLS_ENABLED}, fault: {FAULT_MODE}]"
    )
    traffic_task = None
    if TRAFFIC_INTERVAL_SECONDS > 0 and DOWNSTREAM_URLS:
        traffic_task = asyncio.create_task(generate_traffic())
    yield
    if traffic_task:
        traffic_task.cancel()
    logger.info(f"Stopping {SERVICE_NAME}")


app = FastAPI(
    title=f"Workload Service: {SERVICE_NAME}",
    version="1.0.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    start_time = time.time()
    endpoint = request.url.path
    status_code = 500

    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    finally:
        duration = time.time() - start_time
        REQUEST_COUNT.labels(
            method=request.method,
            endpoint=endpoint,
            status_code=str(status_code),
        ).inc()
        REQUEST_DURATION.labels(endpoint=endpoint).observe(duration)


def _error_chain(exc: BaseException):
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or exc.__context__


def is_tls_error(exc: BaseException) -> bool:
    """True if the failure happened during TLS negotiation (anywhere in the exception chain)."""
    for e in _error_chain(exc):
        text = repr(e).lower()
        if isinstance(e, ssl.SSLError) or "ssl" in text or "tls" in text or "handshake" in text:
            return True
    return False


def describe_error(exc: BaseException) -> str:
    """httpx often wraps SSL errors with an empty message; surface the root cause."""
    parts = [str(e) or type(e).__name__ for e in _error_chain(exc)]
    return " <- ".join(dict.fromkeys(p for p in parts if p))


async def generate_traffic():
    """Background load generator: exercises the downstream chain at a steady rate."""
    while True:
        try:
            await handle_api()
        except Exception as exc:  # never let the generator die
            logger.warning(f"traffic generator error: {exc}")
        await asyncio.sleep(TRAFFIC_INTERVAL_SECONDS)


@app.get("/health", summary="Health Check")
async def health():
    """Returns the operational status and cryptographic capabilities of the service."""
    return {
        "status": "healthy",
        "service": SERVICE_NAME,
        "crypto_profile": crypto_profile.profile_type.value,
        "tls_enabled": TLS_ENABLED,
        "fault_mode": FAULT_MODE,
        "supported_protocols": list(crypto_profile.supported_protocols),
        "metadata": crypto_profile.metadata,
        "timestamp": time.time(),
    }


@app.get("/metrics", summary="Prometheus Metrics")
async def metrics():
    """Exposes Prometheus telemetry for request counts, latencies, and TLS negotiation failures."""
    return Response(content=generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@app.get("/api", summary="Workload API Endpoint")
async def handle_api():
    """
    Main workload endpoint.
    Performs local work and chains requests to downstream dependencies using the configured client SSL context.
    """
    downstream_responses = []

    # Test-only failure injection used to demonstrate telemetry-driven rollback
    if FAULT_MODE == "latency":
        await asyncio.sleep(FAULT_LATENCY_MS / 1000)
    elif FAULT_MODE == "error" and random.random() < 0.5:
        return Response(
            content='{"status":"error","reason":"injected fault"}',
            status_code=503,
            media_type="application/json",
        )

    if DOWNSTREAM_URLS:
        # Build client SSL context matching this service's profile
        client_ssl_context = None
        if TLS_ENABLED or any(url.startswith("https://") for url in DOWNSTREAM_URLS):
            ca_path = CA_CERT_PATH if os.path.exists(CA_CERT_PATH) else None
            client_ssl_context = create_client_ssl_context(
                crypto_profile, ca_file=ca_path, verify=bool(ca_path)
            )

        async with httpx.AsyncClient(
            verify=client_ssl_context if client_ssl_context else True,
            timeout=5.0,
        ) as client:
            for url in DOWNSTREAM_URLS:
                target_name = url.split("/")[2] if "://" in url else url
                target_name = target_name.split(":")[0]
                try:
                    resp = await client.get(url)
                    success = resp.status_code == 200
                    DOWNSTREAM_REQUEST_COUNT.labels(
                        target_service=target_name,
                        status="success" if success else "error",
                        crypto_profile=crypto_profile.profile_type.value,
                    ).inc()

                    try:
                        resp_data = resp.json()
                    except Exception:
                        resp_data = resp.text

                    downstream_responses.append(
                        {
                            "target": url,
                            "status_code": resp.status_code,
                            "data": resp_data,
                            "success": success,
                        }
                    )
                except Exception as exc:
                    err_msg = describe_error(exc)
                    logger.error(f"Downstream call to {url} failed: {err_msg}")

                    # Track TLS/SSL specific errors in Prometheus
                    if is_tls_error(exc):
                        TLS_HANDSHAKE_FAILURES.labels(
                            target_service=target_name,
                            reason="tls_version_or_cipher_mismatch",
                        ).inc()

                    DOWNSTREAM_REQUEST_COUNT.labels(
                        target_service=target_name,
                        status="failed",
                        crypto_profile=crypto_profile.profile_type.value,
                    ).inc()

                    downstream_responses.append(
                        {
                            "target": url,
                            "status_code": None,
                            "error": err_msg,
                            "success": False,
                        }
                    )

    return {
        "service": SERVICE_NAME,
        "crypto_profile": crypto_profile.profile_type.value,
        "status": "ok",
        "timestamp": time.time(),
        "downstream_count": len(DOWNSTREAM_URLS),
        "downstream_results": downstream_responses,
    }


def build_server_config():
    """
    Builds the uvicorn config. With TLS enabled, the server SSLContext is forced to the
    profile's exact TLS version range (e.g. MIGRATED = TLS 1.3 only), so incompatible clients
    really fail during the handshake.
    """
    import uvicorn

    cert_file = os.getenv("SERVER_CERT_PATH", "testbed/certs/server.crt")
    key_file = os.getenv("SERVER_KEY_PATH", "testbed/certs/server.key")
    use_tls = TLS_ENABLED and os.path.exists(cert_file) and os.path.exists(key_file)
    config = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=SERVICE_PORT,
        ssl_keyfile=key_file if use_tls else None,
        ssl_certfile=cert_file if use_tls else None,
    )
    config.load()
    if use_tls and config.ssl is not None:
        config.ssl.minimum_version = crypto_profile.min_tls_version
        config.ssl.maximum_version = crypto_profile.max_tls_version
        if crypto_profile.profile_type == CryptoProfileType.LEGACY:
            config.ssl.set_ciphers(crypto_profile.ciphers)
    return config


if __name__ == "__main__":
    import uvicorn

    uvicorn.Server(build_server_config()).run()
