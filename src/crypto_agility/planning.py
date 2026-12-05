"""
Migration Planning (M7).

Strategy Pattern: every planner implements the same `Planner` protocol
(`generate_plan(state) -> MigrationPlan`), so the orchestrator, the API and the
experiment runner can swap planners without knowing which one they hold.

Planners:
- ManualPlanner:    a static, human-written sequence (the baseline).
- HeuristicPlanner: deterministic, dependency- and compatibility-aware greedy planner.
- RLPlanner:        lives in `crypto_agility.rl.planner` (M10) and implements the same protocol.

Planners only PROPOSE steps. Every step is re-checked by the Compatibility Engine and the
Safety Policy inside the orchestrator before anything is executed.
"""

from __future__ import annotations

import datetime
from datetime import timezone
from typing import Dict, List, Optional, Protocol, Tuple

import networkx as nx
from pydantic import BaseModel, Field

from crypto_agility.compatibility import compatibility_engine

# Profiles form a ladder: a service moves one rung at a time when planned carefully.
PROFILE_LADDER: List[str] = ["LEGACY", "HYBRID_CAPABLE", "MIGRATED"]
CRITICALITY_RANK: Dict[str, int] = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 3}

# Services in these states are mid-flight or need a human; planners leave them alone.
UNPLANNABLE_STATES = {"FAILED", "ROLLBACK_PENDING", "ROLLING_BACK", "MIGRATING", "MONITORING"}


def rung(profile: str) -> int:
    return PROFILE_LADDER.index(profile.upper())


class ServiceNode(BaseModel):
    """What a planner needs to know about one service."""

    name: str
    crypto_profile: str = "LEGACY"
    migration_state: str = "DISCOVERED"
    criticality: str = "MEDIUM"
    risk: float = Field(0.3, ge=0.0, le=1.0, description="Estimated chance a change to this service misbehaves")
    rollback_count: int = 0


class PlanningState(BaseModel):
    """Snapshot of the environment handed to a planner."""

    services: List[ServiceNode]
    dependencies: List[Tuple[str, str]] = Field(
        default_factory=list, description="(source, target): source depends on (calls) target"
    )
    target_profile: str = "MIGRATED"

    def service(self, name: str) -> ServiceNode:
        for s in self.services:
            if s.name == name:
                return s
        raise KeyError(name)

    def graph(self) -> nx.DiGraph:
        G = nx.DiGraph()
        G.add_nodes_from(s.name for s in self.services)
        G.add_edges_from(self.dependencies)
        return G


class MigrationStep(BaseModel):
    order: int
    service: str
    from_profile: str
    to_profile: str
    reason: str


class MigrationPlan(BaseModel):
    planner: str
    target_profile: str
    steps: List[MigrationStep] = Field(default_factory=list)
    unplanned: Dict[str, str] = Field(
        default_factory=dict, description="Services that could not be planned, with the reason"
    )
    warnings: List[str] = Field(default_factory=list)
    generated_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(timezone.utc))


class Planner(Protocol):
    """Common planner interface (Strategy Pattern)."""

    name: str

    def generate_plan(self, state: PlanningState) -> MigrationPlan:
        ...


def neighbour_profiles(
    state: PlanningState, profiles: Dict[str, str], service: str
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Returns (upstream callers, downstream targets) of `service` with their current profiles."""
    callers = [{"name": s, "crypto_profile": profiles[s]} for s, t in state.dependencies if t == service]
    targets = [{"name": t, "crypto_profile": profiles[t]} for s, t in state.dependencies if s == service]
    return callers, targets


class ManualPlanner:
    """
    Baseline planner: replays a fixed, human-written runbook.

    By default the runbook is "every service, alphabetically, straight to the target profile",
    which is what a team without dependency awareness would typically do. A custom sequence of
    (service, profile) pairs can be supplied instead. It performs no compatibility reasoning.
    """

    name = "manual"

    def __init__(self, sequence: Optional[List[Tuple[str, str]]] = None):
        self.sequence = sequence

    def generate_plan(self, state: PlanningState) -> MigrationPlan:
        target = state.target_profile.upper()
        sequence = self.sequence or [(s.name, target) for s in sorted(state.services, key=lambda s: s.name)]
        profiles = {s.name: s.crypto_profile.upper() for s in state.services}

        plan = MigrationPlan(planner=self.name, target_profile=target)
        for position, (name, profile) in enumerate(sequence, start=1):
            if name not in profiles:
                plan.warnings.append(f"Runbook mentions unknown service '{name}'; skipped.")
                continue
            if rung(profiles[name]) >= rung(profile):
                continue  # already there (e.g. on a re-plan after partial progress)
            plan.steps.append(
                MigrationStep(
                    order=len(plan.steps) + 1,
                    service=name,
                    from_profile=profiles[name],
                    to_profile=profile.upper(),
                    reason=f"Static runbook position {position}: move {name} to {profile.upper()}.",
                )
            )
            profiles[name] = profile.upper()
        return plan


class HeuristicPlanner:
    """
    Deterministic greedy planner.

    Repeatedly picks the best service that can safely move up one rung of the profile ladder:
      1. it must not be mid-flight or failed (current migration state);
      2. dependency readiness: before going HYBRID_CAPABLE, everything it calls must already be
         HYBRID_CAPABLE or better (leaf-first, so servers learn the new protocol before clients
         start offering it); members of a dependency cycle are relaxed against each other;
      3. the Compatibility Engine must report every edge stays negotiable after the change.
    Among safe candidates it prefers (in order): the lower rung (finish the HYBRID bridge first),
    lower criticality, fewer past rollbacks, lower risk, smaller blast radius (fewer dependents),
    then name. Ties are therefore always broken the same way.
    """

    name = "heuristic"

    def generate_plan(self, state: PlanningState) -> MigrationPlan:
        target = state.target_profile.upper()
        G = state.graph()
        profiles = {s.name: s.crypto_profile.upper() for s in state.services}
        info = {s.name: s for s in state.services}
        blast_radius = {n: len(nx.ancestors(G, n)) for n in G.nodes}
        cycle_peers: Dict[str, set] = {}
        for component in nx.strongly_connected_components(G):
            if len(component) > 1:
                for n in component:
                    cycle_peers[n] = set(component)

        plan = MigrationPlan(planner=self.name, target_profile=target)
        if cycle_peers:
            plan.warnings.append(
                "Dependency cycle detected among "
                + ", ".join(sorted(cycle_peers))
                + "; readiness is relaxed inside the cycle (HYBRID_CAPABLE accepts both old and new peers)."
            )

        while True:
            candidates = []
            waiting: Dict[str, str] = {}
            for name in sorted(profiles):
                svc = info[name]
                if rung(profiles[name]) >= rung(target):
                    continue
                if svc.migration_state.upper() in UNPLANNABLE_STATES:
                    waiting[name] = f"current state {svc.migration_state} needs attention before planning"
                    continue

                next_profile = PROFILE_LADDER[rung(profiles[name]) + 1]
                deps_not_ready = [
                    t
                    for s, t in state.dependencies
                    if s == name and rung(profiles[t]) < rung("HYBRID_CAPABLE") and t not in cycle_peers.get(name, set())
                ]
                if deps_not_ready:
                    waiting[name] = f"waiting for its dependencies to become HYBRID_CAPABLE first: {', '.join(sorted(deps_not_ready))}"
                    continue

                callers, targets = neighbour_profiles(state, profiles, name)
                check = compatibility_engine.validate_proposed_migration(
                    service_name=name,
                    current_capability=profiles[name],
                    proposed_capability=next_profile,
                    upstream_callers=callers,
                    downstream_targets=targets,
                )
                if not check.is_safe:
                    waiting[name] = "compatibility blocker: " + "; ".join(check.blockers)
                    continue

                key = (
                    rung(next_profile),
                    CRITICALITY_RANK.get(svc.criticality.upper(), 1),
                    svc.rollback_count,
                    round(svc.risk, 3),
                    blast_radius.get(name, 0),
                    name,
                )
                candidates.append((key, name, next_profile, len(targets)))

            if not candidates:
                plan.unplanned = waiting
                break

            key, name, next_profile, dep_count = min(candidates)
            svc = info[name]
            reason = (
                f"{name}: {profiles[name]} -> {next_profile}. "
                f"Dependencies ready ({dep_count} downstream, all HYBRID_CAPABLE or better); "
                f"compatibility check passed for every edge; criticality {svc.criticality}; "
                f"risk {svc.risk:.2f}; blast radius {blast_radius.get(name, 0)} upstream service(s)"
                + (f"; {svc.rollback_count} previous rollback(s)" if svc.rollback_count else "")
                + "."
            )
            plan.steps.append(
                MigrationStep(
                    order=len(plan.steps) + 1,
                    service=name,
                    from_profile=profiles[name],
                    to_profile=next_profile,
                    reason=reason,
                )
            )
            profiles[name] = next_profile

        return plan


def get_planner(name: str) -> Planner:
    """Factory used by the API and experiment runner."""
    key = name.lower().strip()
    if key == "manual":
        return ManualPlanner()
    if key == "heuristic":
        return HeuristicPlanner()
    if key == "rl":
        from crypto_agility.rl.planner import RLPlanner  # optional dependency (M10)

        return RLPlanner.load_default()
    raise ValueError(f"Unknown planner '{name}'. Choose manual, heuristic or rl.")


def planning_state_from_db(db, target_profile: str = "MIGRATED") -> PlanningState:
    """Builds a PlanningState from the inventory tables (services, dependencies, rollbacks)."""
    from crypto_agility.models import Dependency, RollbackEvent, Service

    services = db.query(Service).order_by(Service.name).all()
    by_id = {s.id: s for s in services}
    nodes = []
    for s in services:
        labels = s.labels or {}
        try:
            risk = float(labels.get("crypto.agility/risk", 0.3))
        except (TypeError, ValueError):
            risk = 0.3
        nodes.append(
            ServiceNode(
                name=s.name,
                crypto_profile=s.crypto_profile or "LEGACY",
                migration_state=s.migration_state or "DISCOVERED",
                criticality=s.criticality or "MEDIUM",
                risk=min(max(risk, 0.0), 1.0),
                rollback_count=db.query(RollbackEvent).filter(RollbackEvent.service_name == s.name).count(),
            )
        )
    edges = [
        (by_id[d.source_service_id].name, by_id[d.target_service_id].name)
        for d in db.query(Dependency).all()
        if d.source_service_id in by_id and d.target_service_id in by_id
    ]
    return PlanningState(services=nodes, dependencies=sorted(set(edges)), target_profile=target_profile)
