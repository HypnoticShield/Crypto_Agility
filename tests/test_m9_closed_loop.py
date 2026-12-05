"""M9: closed-loop orchestration, safety policy and rollback (on the digital twin and a fake cluster)."""

import pytest

from crypto_agility.executor import KubernetesExecutor
from crypto_agility.orchestrator import FaultInjection, InMemoryRecorder, Orchestrator
from crypto_agility.planning import HeuristicPlanner, ManualPlanner
from crypto_agility.policy import HealthVerdict, SafetyPolicy
from crypto_agility.simulation import DigitalTwin, DigitalTwinExecutor, DigitalTwinTelemetry
from crypto_agility.telemetry import TelemetrySample
from tests.fakes import FakeAppsV1Api, make_deployment

POLICY = SafetyPolicy(observation_window_seconds=30)


def twin_orchestrator(twin, fault=None, telemetry_available=True):
    recorder = InMemoryRecorder()
    orch = Orchestrator(
        DigitalTwinExecutor(twin),
        DigitalTwinTelemetry(twin, available=telemetry_available),
        recorder=recorder,
        policy=POLICY,
        fault=fault,
    )

    def get_state(states):
        counts = {}
        for rb in recorder.rollbacks:
            counts[rb["service"]] = counts.get(rb["service"], 0) + 1
        return twin.planning_state(states=states, rollback_counts=counts)

    return orch, recorder, get_state


# --- policy ------------------------------------------------------------------------


def sample(requests=100, failures=0, hs=0, p95=20.0):
    return TelemetrySample(service="x", window_seconds=30, requests=requests, failures=failures, handshake_failures=hs, p95_latency_ms=p95)


def test_policy_healthy_and_unhealthy_rules():
    assert POLICY.assess(sample(), sample(failures=2)).verdict == HealthVerdict.HEALTHY
    bad_err = POLICY.assess(sample(), sample(failures=20))
    assert bad_err.verdict == HealthVerdict.UNHEALTHY and "Error rate" in bad_err.reasons[0]
    bad_hs = POLICY.assess(sample(), sample(hs=1, failures=1))
    assert bad_hs.verdict == HealthVerdict.UNHEALTHY and "handshake" in bad_hs.reasons[0]
    bad_lat = POLICY.assess(sample(p95=100), sample(p95=200))
    assert bad_lat.verdict == HealthVerdict.UNHEALTHY and "latency" in bad_lat.reasons[0]
    nodata = POLICY.assess(sample(), sample(requests=0))
    assert nodata.verdict == HealthVerdict.INCONCLUSIVE and not nodata.acceptable(POLICY)


def test_policy_preconditions():
    ok = POLICY.check_preconditions(True, [], True, True, True, [])
    assert ok.allowed
    no = POLICY.check_preconditions(False, ["boom"], False, False, True, [])
    assert not no.allowed and len(no.reasons) == 3


def test_policy_loads_yaml(tmp_path):
    p = tmp_path / "p.yaml"
    p.write_text("max_error_rate: 0.01\nobservation_window_seconds: 5\n")
    pol = SafetyPolicy.load(str(p))
    assert pol.max_error_rate == 0.01 and pol.observation_window_seconds == 5


# --- closed loop on the digital twin --------------------------------------------------


async def test_healthy_migration_completes():
    twin = DigitalTwin.testbed()
    orch, rec, get_state = twin_orchestrator(twin)
    loop = await orch.run_closed_loop(HeuristicPlanner(), get_state)
    assert loop.success, loop.message
    assert twin.all_at("MIGRATED")
    assert loop.rollbacks == 0 and loop.compatibility_blocks == 0
    assert twin.degraded_seconds == 0
    assert all(state == "COMPLETED" for state in orch.states.values())


async def test_unhealthy_migration_is_detected_rolled_back_and_replanned():
    twin = DigitalTwin.testbed()
    fault = FaultInjection(service="service-b", mode="error", on_profile="MIGRATED")
    orch, rec, get_state = twin_orchestrator(twin, fault=fault)

    first_plan = HeuristicPlanner().generate_plan(get_state({}))
    run = await orch.execute_plan(first_plan, get_state({}))
    # detected, further migration stopped, rolled back, verified
    assert run.status == "ROLLED_BACK"
    assert run.steps[-1].service == "service-b" and run.steps[-1].status == "ROLLED_BACK"
    assert "Error rate" in run.steps[-1].detail
    assert len(run.steps) < len(first_plan.steps)
    assert twin.services["service-b"].profile == "HYBRID_CAPABLE"
    assert rec.rollbacks == [{"service": "service-b", "reason": run.steps[-1].detail, "verified": True}]
    assert orch.states["service-b"] == "ROLLED_BACK"
    # the timeline explains what happened, in order
    types = [e["type"] for e in rec.events]
    for expected in ("FAULT_INJECTION", "TELEMETRY", "STOP", "RECOVERY", "RESULT"):
        assert expected in types
    assert types.index("TELEMETRY") < types.index("STOP") < types.index("RECOVERY")
    path = [t[2] for t in rec.transitions if t[0] == "service-b"][-6:]
    assert path == ["MIGRATING", "MONITORING", "FAILED", "ROLLBACK_PENDING", "ROLLING_BACK", "ROLLED_BACK"]

    # closing the loop: re-plan and finish
    loop = await orch.run_closed_loop(HeuristicPlanner(), get_state)
    assert loop.success and twin.all_at("MIGRATED")


async def test_stale_inventory_failure_is_caught_by_telemetry():
    """Inventory says service-a is HYBRID but it really is LEGACY: rules pass, telemetry catches it."""
    twin = DigitalTwin.testbed()
    twin.recorded_overrides["service-a"] = "HYBRID_CAPABLE"
    orch, rec, get_state = twin_orchestrator(twin)
    loop = await orch.run_closed_loop(HeuristicPlanner(), get_state, refresh_inventory=twin.rediscover)
    assert loop.rollbacks == 1
    assert "handshake" in loop.runs[0].message.lower()
    assert loop.replans == 1
    assert loop.success and twin.all_at("MIGRATED")
    assert any(e["type"] == "REDISCOVER" for e in rec.events)


async def test_manual_baseline_is_blocked_by_compatibility_gate():
    twin = DigitalTwin.testbed()
    orch, rec, get_state = twin_orchestrator(twin)
    loop = await orch.run_closed_loop(ManualPlanner(), get_state, max_replans=1)
    assert not loop.success
    assert loop.compatibility_blocks >= 1
    # the gate stopped the unsafe jump before it could break anything
    assert twin.degraded_seconds == 0
    assert orch.states["service-a"] == "BLOCKED" or orch.states["client-service"] == "BLOCKED"


async def test_no_telemetry_means_no_change():
    twin = DigitalTwin.testbed()
    orch, rec, get_state = twin_orchestrator(twin, telemetry_available=False)
    run = await orch.execute_plan(HeuristicPlanner().generate_plan(get_state({})), get_state({}))
    assert run.status == "BLOCKED"
    assert "Telemetry is unavailable" in run.steps[0].detail
    assert all(s.profile == "LEGACY" for s in twin.services.values())


async def test_rl_or_any_planner_cannot_bypass_checks():
    """A planner that proposes an unsafe first step is stopped before execution."""
    twin = DigitalTwin.testbed()
    orch, rec, get_state = twin_orchestrator(twin)
    unsafe = ManualPlanner([("service-b", "MIGRATED")])
    run = await orch.execute_plan(unsafe.generate_plan(get_state({})), get_state({}))
    assert run.status == "BLOCKED" and run.compatibility_blocks == 1
    assert twin.services["service-b"].profile == "LEGACY"


# --- closed loop against the (fake) Kubernetes API ----------------------------------------


class ScriptedTelemetry:
    """Healthy baseline, unhealthy after the change, healthy again after rollback."""

    def __init__(self):
        self.calls = 0

    async def available(self):
        return True

    async def wait(self, seconds):
        pass

    async def capture(self, service, window_seconds):
        self.calls += 1
        if self.calls == 2:  # the observation right after apply
            return TelemetrySample(service=service, window_seconds=30, requests=100, failures=40, handshake_failures=40, p95_latency_ms=20)
        return TelemetrySample(service=service, window_seconds=30, requests=100, failures=0, handshake_failures=0, p95_latency_ms=20)


async def test_kubernetes_executor_rollback_in_the_loop():
    api = FakeAppsV1Api([make_deployment("service-b")])
    orch = Orchestrator(
        KubernetesExecutor(apps_api=api, rollout_timeout=1, poll_interval=0.01),
        ScriptedTelemetry(),
        policy=POLICY,
    )
    twin = DigitalTwin.testbed()
    state = twin.planning_state()
    plan = ManualPlanner([("service-b", "HYBRID_CAPABLE")]).generate_plan(state)
    run = await orch.execute_plan(plan, state)
    assert run.status == "ROLLED_BACK"
    assert api.env("service-b", "CRYPTO_PROFILE") == "LEGACY"
    assert len(api.patches) == 2  # apply + rollback, nothing else touched
