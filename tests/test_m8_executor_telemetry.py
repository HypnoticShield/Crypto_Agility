"""M8: KubernetesExecutor (against an in-memory fake API) and Prometheus telemetry queries."""

import httpx
import pytest

from crypto_agility.executor import KubernetesExecutor, MigrationChange
from crypto_agility.telemetry import PrometheusTelemetry
from tests.fakes import FakeAppsV1Api, make_deployment


@pytest.fixture
def api():
    return FakeAppsV1Api(
        [
            make_deployment("service-b"),
            make_deployment("prometheus", role="monitoring"),
            make_deployment("other", namespace="kube-system"),
        ]
    )


@pytest.fixture
def executor(api):
    return KubernetesExecutor(apps_api=api, allowed_namespace="crypto-testbed", rollout_timeout=1, poll_interval=0.01)


async def test_validate_accepts_testbed_workload(executor):
    result = await executor.validate(MigrationChange(service="service-b", namespace="crypto-testbed", to_profile="HYBRID_CAPABLE"))
    assert result.ok, result.reasons


async def test_validate_rejects_other_namespace(executor):
    result = await executor.validate(MigrationChange(service="other", namespace="kube-system", to_profile="MIGRATED"))
    assert not result.ok
    assert "not the approved testbed namespace" in result.reasons[0]


async def test_validate_rejects_non_workload_deployments(executor):
    result = await executor.validate(MigrationChange(service="prometheus", namespace="crypto-testbed", to_profile="MIGRATED"))
    assert not result.ok
    assert "role=workload" in result.reasons[0]


async def test_validate_rejects_unknown_profile(executor):
    result = await executor.validate(MigrationChange(service="service-b", namespace="crypto-testbed", to_profile="QUANTUM_MAGIC"))
    assert not result.ok


async def test_snapshot_apply_rollout_and_rollback(executor, api):
    change = MigrationChange(service="service-b", namespace="crypto-testbed", to_profile="MIGRATED")
    snap = await executor.snapshot(change)
    assert snap.crypto_profile == "LEGACY" and snap.label_profile == "LEGACY"

    await executor.apply(change)
    assert api.env("service-b", "CRYPTO_PROFILE") == "MIGRATED"
    assert api.read_namespaced_deployment("service-b", "crypto-testbed").metadata.labels["crypto.agility/capability"] == "MIGRATED"
    status = await executor.wait_rollout("service-b", "crypto-testbed")
    assert status.ready

    await executor.rollback(snap)
    assert api.env("service-b", "CRYPTO_PROFILE") == "LEGACY"
    assert api.env("service-b", "FAULT_MODE") == "none"
    assert api.read_namespaced_deployment("service-b", "crypto-testbed").metadata.labels["crypto.agility/capability"] == "LEGACY"


async def test_only_profile_env_and_label_are_patched(executor, api):
    await executor.apply(MigrationChange(service="service-b", namespace="crypto-testbed", to_profile="HYBRID_CAPABLE"))
    _, _, body = api.patches[-1]
    env_names = {e["name"] for e in body["spec"]["template"]["spec"]["containers"][0]["env"]}
    assert env_names == {"CRYPTO_PROFILE", "FAULT_MODE"}
    assert set(body["metadata"]["labels"]) == {"crypto.agility/capability"}


async def test_rollout_timeout_is_reported():
    api = FakeAppsV1Api([make_deployment("service-b")], rollout_completes=False)
    ex = KubernetesExecutor(apps_api=api, rollout_timeout=0, poll_interval=0.01)
    await ex.apply(MigrationChange(service="service-b", to_profile="HYBRID_CAPABLE"))
    status = await ex.wait_rollout("service-b", "crypto-testbed")
    assert not status.ready and "timed out" in status.message


def prometheus_stub(values):
    """Answers each PromQL query with the value of the first matching key fragment."""

    def handler(request):
        q = request.url.params["query"]
        result = []
        for fragment, value in values.items():
            if fragment in q:
                result = [{"metric": {}, "value": [0, str(value)]}]
                break
        return httpx.Response(200, json={"status": "success", "data": {"resultType": "vector", "result": result}})

    return httpx.MockTransport(handler)


async def test_prometheus_capture_combines_queries():
    values = {
        'status!="success"': 3,
        "tls_handshake_failures_total": 2,
        'status_code=~"5.."': 1,
        "histogram_quantile": 0.25,
        "downstream_requests_total": 50,
        "http_requests_total": 20,
        "vector(1)": 1,
    }
    tel = PrometheusTelemetry(base_url="http://prom", transport=prometheus_stub(values))
    assert await tel.available()
    sample = await tel.capture("service-b", 30)
    assert sample.requests == 50 + 50 + 20
    assert sample.failures == 3 + 3 + 1
    assert sample.handshake_failures == 2
    assert sample.p95_latency_ms == 250
    assert 0 < sample.error_rate < 0.1


def test_queries_scope_to_service_and_window():
    q = PrometheusTelemetry.queries("service-a", 30)
    assert '[30s]' in q["incoming_total"]
    assert 'target_service=~"service-a([.:].*)?"' in q["incoming_failed"]
    assert 'service="service-a"' in q["api_5xx"]


async def test_prometheus_unavailable():
    def boom(request):
        raise httpx.ConnectError("refused")

    tel = PrometheusTelemetry(base_url="http://prom", transport=httpx.MockTransport(boom))
    assert not await tel.available()
