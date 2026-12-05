"""M7: ManualPlanner and HeuristicPlanner behaviour."""

from crypto_agility.compatibility import compatibility_engine
from crypto_agility.planning import (
    HeuristicPlanner,
    ManualPlanner,
    PlanningState,
    ServiceNode,
    get_planner,
)

TESTBED_EDGES = [
    ("client-service", "service-a"),
    ("service-a", "service-b"),
    ("service-a", "service-c"),
]


def testbed_state(**overrides) -> PlanningState:
    crit = {"client-service": "HIGH", "service-a": "HIGH", "service-b": "MEDIUM", "service-c": "LOW"}
    services = [ServiceNode(name=n, criticality=c, **overrides.get(n, {})) for n, c in crit.items()]
    return PlanningState(services=services, dependencies=TESTBED_EDGES, target_profile="MIGRATED")


def replay_is_safe(state: PlanningState, plan) -> bool:
    """Applies the plan step by step and checks the compatibility engine accepts every step."""
    profiles = {s.name: s.crypto_profile for s in state.services}
    for step in plan.steps:
        callers = [{"name": s, "crypto_profile": profiles[s]} for s, t in state.dependencies if t == step.service]
        targets = [{"name": t, "crypto_profile": profiles[t]} for s, t in state.dependencies if s == step.service]
        check = compatibility_engine.validate_proposed_migration(
            step.service, profiles[step.service], step.to_profile, callers, targets
        )
        if not check.is_safe:
            return False
        profiles[step.service] = step.to_profile
    return True


def test_manual_planner_replays_static_sequence():
    plan = ManualPlanner().generate_plan(testbed_state())
    assert [s.service for s in plan.steps] == ["client-service", "service-a", "service-b", "service-c"]
    assert all(s.to_profile == "MIGRATED" for s in plan.steps)
    assert all("Static runbook" in s.reason for s in plan.steps)


def test_manual_planner_custom_sequence_and_skips_done_steps():
    state = testbed_state(**{"service-b": {"crypto_profile": "HYBRID_CAPABLE"}})
    plan = ManualPlanner([("service-b", "HYBRID_CAPABLE"), ("service-c", "HYBRID_CAPABLE")]).generate_plan(state)
    assert [(s.service, s.to_profile) for s in plan.steps] == [("service-c", "HYBRID_CAPABLE")]


def test_manual_baseline_is_unsafe_on_testbed():
    """The naive baseline jumps a server to MIGRATED while its callers are LEGACY."""
    state = testbed_state()
    assert not replay_is_safe(state, ManualPlanner().generate_plan(state))


def test_heuristic_is_deterministic():
    state = testbed_state()
    a = HeuristicPlanner().generate_plan(state)
    b = HeuristicPlanner().generate_plan(state)
    assert [s.model_dump() for s in a.steps] == [s.model_dump() for s in b.steps]


def test_heuristic_plan_is_complete_and_safe():
    state = testbed_state()
    plan = HeuristicPlanner().generate_plan(state)
    assert replay_is_safe(state, plan)
    assert plan.unplanned == {}
    # 4 services x 2 rungs
    assert len(plan.steps) == 8
    final = {}
    for step in plan.steps:
        final[step.service] = step.to_profile
    assert set(final.values()) == {"MIGRATED"}


def test_dependency_constraints_shape_the_order():
    plan = HeuristicPlanner().generate_plan(testbed_state())
    order = [(s.service, s.to_profile) for s in plan.steps]
    hybrid = [s for s, p in order if p == "HYBRID_CAPABLE"]
    # leaves first, then service-a, then the client
    assert hybrid.index("service-b") < hybrid.index("service-a")
    assert hybrid.index("service-c") < hybrid.index("service-a")
    assert hybrid.index("service-a") < hybrid.index("client-service")
    # among the two leaves, LOW criticality goes first
    assert hybrid[0] == "service-c"
    # the whole HYBRID bridge is built before anything goes strict
    first_migrated = next(i for i, (_, p) in enumerate(order) if p == "MIGRATED")
    assert all(p == "HYBRID_CAPABLE" for _, p in order[:first_migrated])


def test_heuristic_avoids_incompatible_candidates():
    """With a LEGACY client stuck in FAILED, nothing it calls may go strict."""
    state = testbed_state(**{"client-service": {"migration_state": "FAILED"}})
    plan = HeuristicPlanner().generate_plan(state)
    assert replay_is_safe(state, plan)
    assert ("service-a", "MIGRATED") not in [(s.service, s.to_profile) for s in plan.steps]
    assert "client-service" in plan.unplanned
    assert "compatibility blocker" in plan.unplanned["service-a"]


def test_heuristic_produces_human_readable_reasons():
    plan = HeuristicPlanner().generate_plan(testbed_state())
    first = plan.steps[0]
    assert first.service in first.reason
    assert "compatibility check passed" in first.reason
    assert "criticality" in first.reason


def test_heuristic_handles_cycles():
    state = PlanningState(
        services=[ServiceNode(name="x"), ServiceNode(name="y")],
        dependencies=[("x", "y"), ("y", "x")],
    )
    plan = HeuristicPlanner().generate_plan(state)
    assert plan.warnings and "cycle" in plan.warnings[0]
    assert replay_is_safe(state, plan)
    assert len(plan.steps) == 4


def test_planner_factory():
    assert get_planner("manual").name == "manual"
    assert get_planner("Heuristic").name == "heuristic"
