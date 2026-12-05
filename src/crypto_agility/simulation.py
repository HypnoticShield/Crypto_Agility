"""
Digital Twin of the testbed (used by M9 demos, M10 RL training and M11 experiments).

The twin keeps the ACTUAL crypto profile of every service, which can differ from what the
inventory RECORDED (stale inventory is a realistic failure: someone changed a service by hand).
Traffic flows along every dependency edge; an edge whose two actual profiles cannot negotiate
TLS (per the Compatibility Engine's matrix) fails every request with a handshake failure.

`DigitalTwinExecutor` and `DigitalTwinTelemetry` implement the same Executor / TelemetryProvider
interfaces as the Kubernetes and Prometheus adapters, so the orchestrator code is identical in
both modes. Time is simulated: waiting 30 s costs nothing.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from crypto_agility.compatibility import compatibility_engine
from crypto_agility.executor import MigrationChange, RolloutStatus, Snapshot, ValidationResult
from crypto_agility.planning import PROFILE_LADDER, PlanningState, ServiceNode
from crypto_agility.telemetry import TelemetrySample

REQUESTS_PER_SECOND_PER_EDGE = 2.0
ROLLOUT_SECONDS = 10


@dataclass
class TwinService:
    name: str
    profile: str = "LEGACY"
    criticality: str = "MEDIUM"
    risk: float = 0.3
    fault: str = "none"  # active fault: none | error | latency
    # Scenario-defined problems that appear the first time the service is moved to a profile,
    # e.g. {"MIGRATED": "error"}: the first rollout hits a bug, a later retry succeeds.
    hidden_faults: Dict[str, str] = field(default_factory=dict)


class DigitalTwin:
    def __init__(
        self,
        services: List[TwinService],
        dependencies: List[Tuple[str, str]],
        seed: int = 0,
        random_failure_scale: float = 0.0,
        recorded_overrides: Optional[Dict[str, str]] = None,
    ):
        self.services: Dict[str, TwinService] = {s.name: s for s in services}
        self.dependencies = list(dependencies)
        self.rng = random.Random(seed)
        self.random_failure_scale = random_failure_scale
        # what the inventory believes, where it differs from reality
        self.recorded_overrides: Dict[str, str] = dict(recorded_overrides or {})
        self.clock = 0.0
        self.degraded_seconds = 0.0  # service-seconds during which something was failing

    # -- construction helpers ------------------------------------------------------
    @classmethod
    def testbed(cls, seed: int = 0) -> "DigitalTwin":
        """The 4-service testbed from M2: client-service -> service-a -> {service-b, service-c}."""
        services = [
            TwinService("client-service", criticality="HIGH", risk=0.3),
            TwinService("service-a", criticality="HIGH", risk=0.4),
            TwinService("service-b", criticality="MEDIUM", risk=0.2),
            TwinService("service-c", criticality="LOW", risk=0.1),
        ]
        deps = [("client-service", "service-a"), ("service-a", "service-b"), ("service-a", "service-c")]
        return cls(services, deps, seed=seed)

    @classmethod
    def from_planning_state(cls, state: PlanningState, seed: int = 0) -> "DigitalTwin":
        services = [
            TwinService(s.name, profile=s.crypto_profile.upper(), criticality=s.criticality, risk=s.risk)
            for s in state.services
        ]
        return cls(services, state.dependencies, seed=seed)

    # -- views -----------------------------------------------------------------------
    def recorded_profile(self, name: str) -> str:
        return self.recorded_overrides.get(name, self.services[name].profile)

    def planning_state(self, target_profile: str = "MIGRATED", states: Optional[Dict[str, str]] = None,
                       rollback_counts: Optional[Dict[str, int]] = None) -> PlanningState:
        """What a planner sees: the RECORDED inventory, not necessarily reality."""
        return PlanningState(
            services=[
                ServiceNode(
                    name=s.name,
                    crypto_profile=self.recorded_profile(s.name),
                    migration_state=(states or {}).get(s.name, "DISCOVERED"),
                    criticality=s.criticality,
                    risk=s.risk,
                    rollback_count=(rollback_counts or {}).get(s.name, 0),
                )
                for s in self.services.values()
            ],
            dependencies=self.dependencies,
            target_profile=target_profile,
        )

    def rediscover(self) -> None:
        """Re-running discovery fixes the inventory: recorded profiles match reality again."""
        self.recorded_overrides.clear()

    def broken_edges(self) -> List[Tuple[str, str, str]]:
        broken = []
        for src, tgt in self.dependencies:
            ev = compatibility_engine.evaluate_pair(src, self.services[src].profile, tgt, self.services[tgt].profile)
            if not ev.compatible:
                broken.append((src, tgt, ev.blockers[0] if ev.blockers else "incompatible"))
        return broken

    def all_at(self, profile: str) -> bool:
        return all(s.profile == profile for s in self.services.values())

    # -- dynamics --------------------------------------------------------------------
    def set_profile(self, name: str, profile: str, fault: Optional[str] = None) -> None:
        svc = self.services[name]
        svc.profile = profile
        svc.fault = fault if fault and fault != "none" else "none"
        if svc.fault == "none" and profile in svc.hidden_faults:
            # one-shot: the first rollout to this profile misbehaves, a retry after rollback works
            svc.fault = svc.hidden_faults.pop(profile)
        elif svc.fault == "none" and self.random_failure_scale > 0:
            if self.rng.random() < svc.risk * self.random_failure_scale:
                svc.fault = "error"
        self.recorded_overrides.pop(name, None)  # the executor knows what it just deployed

    def advance(self, seconds: float) -> None:
        degraded = {s for s, t, _ in self.broken_edges()} | {
            n for n, s in self.services.items() if s.fault != "none"
        }
        self.degraded_seconds += len(degraded) * seconds
        self.clock += seconds

    def sample(self, name: str, window_seconds: int) -> TelemetrySample:
        """Telemetry for `name` over the window, given current actual state (deterministic)."""
        svc = self.services[name]
        broken = {(s, t) for s, t, _ in self.broken_edges()}
        per_edge = REQUESTS_PER_SECOND_PER_EDGE * window_seconds
        requests = failures = handshakes = 0.0
        for src, tgt in self.dependencies:
            if name not in (src, tgt):
                continue
            requests += per_edge
            if (src, tgt) in broken:
                failures += per_edge
                handshakes += per_edge
            elif self.services[tgt].fault == "error":
                failures += per_edge * 0.5
        own_requests = per_edge
        requests += own_requests
        if svc.fault == "error":
            failures += own_requests * 0.5
        out_degree = sum(1 for s, _ in self.dependencies if s == name)
        p95 = 20.0 + 5.0 * out_degree + (800.0 if svc.fault == "latency" else 0.0)
        return TelemetrySample(
            service=name,
            window_seconds=window_seconds,
            requests=requests,
            failures=failures,
            handshake_failures=handshakes,
            p95_latency_ms=p95,
        )


class DigitalTwinExecutor:
    """Executor adapter that changes the twin instead of a cluster."""

    def __init__(self, twin: DigitalTwin):
        self.twin = twin

    async def validate(self, change: MigrationChange) -> ValidationResult:
        reasons = []
        if change.service not in self.twin.services:
            reasons.append(f"Service '{change.service}' does not exist in the testbed.")
        if change.to_profile.upper() not in PROFILE_LADDER:
            reasons.append(f"Unknown target profile '{change.to_profile}'.")
        return ValidationResult(ok=not reasons, reasons=reasons)

    async def snapshot(self, change: MigrationChange) -> Snapshot:
        svc = self.twin.services[change.service]
        return Snapshot(
            service=change.service,
            namespace=change.namespace,
            crypto_profile=svc.profile,
            label_profile=svc.profile,
            fault_mode=svc.fault,
        )

    async def apply(self, change: MigrationChange) -> None:
        self.twin.set_profile(change.service, change.to_profile.upper(), change.fault_injection)
        self.twin.advance(ROLLOUT_SECONDS)

    async def wait_rollout(self, service: str, namespace: str) -> RolloutStatus:
        return RolloutStatus(ready=True, message="rollout complete (simulated)", replicas=1, updated_replicas=1, available_replicas=1)

    async def rollback(self, snapshot: Snapshot) -> None:
        svc = self.twin.services[snapshot.service]
        svc.profile = snapshot.crypto_profile or "LEGACY"
        svc.fault = snapshot.fault_mode or "none"
        self.twin.advance(ROLLOUT_SECONDS)


class DigitalTwinTelemetry:
    def __init__(self, twin: DigitalTwin, available: bool = True):
        self.twin = twin
        self._available = available

    async def available(self) -> bool:
        return self._available

    async def capture(self, service: str, window_seconds: int) -> TelemetrySample:
        return self.twin.sample(service, window_seconds)

    async def wait(self, seconds: int) -> None:
        self.twin.advance(seconds)


def generate_scenario(seed: int, min_services: int = 4, max_services: int = 7) -> DigitalTwin:
    """
    Random but reproducible scenario: a layered DAG of services (callers in higher layers),
    mostly LEGACY, with random criticality/risk, occasional hidden faults and stale inventory.
    """
    rng = random.Random(seed)
    n = rng.randint(min_services, max_services)
    names = [f"svc-{i}" for i in range(n)]
    layers = {name: rng.randint(0, 2) for name in names}
    layers[names[0]] = 2  # at least one entry point
    layers[names[-1]] = 0  # at least one leaf
    deps = set()
    for src in names:
        lower = [t for t in names if layers[t] < layers[src]]
        for tgt in rng.sample(lower, k=min(len(lower), rng.randint(1, 2))) if lower else []:
            deps.add((src, tgt))
    services = []
    for name in names:
        svc = TwinService(
            name,
            profile="HYBRID_CAPABLE" if rng.random() < 0.15 else "LEGACY",
            criticality=rng.choice(["LOW", "MEDIUM", "HIGH", "CRITICAL"]),
            risk=round(rng.uniform(0.05, 0.6), 2),
        )
        if rng.random() < 0.2:
            svc.hidden_faults = {"MIGRATED": "error"}
        services.append(svc)
    twin = DigitalTwin(services, sorted(deps), seed=seed, random_failure_scale=0.15)
    if rng.random() < 0.3:
        stale = rng.choice(names)
        if twin.services[stale].profile == "LEGACY":
            twin.recorded_overrides[stale] = "HYBRID_CAPABLE"
    return twin
