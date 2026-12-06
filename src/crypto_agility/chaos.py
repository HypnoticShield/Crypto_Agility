"""
Chaos mode: inject random TLS handshake failures and compare how planners cope.

A seeded chaos plan picks services whose next rollout to a profile will fail (a one-shot fault:
the first attempt breaks, a retry after rollback works, just like a bad canary) and adds random
per-rollout failures scaled by each service's risk. Every planner gets an identical copy of the
current digital twin with the same chaos, and runs through the real Orchestrator (compatibility
gate, safety policy, telemetry verdicts, rollback, re-planning). The live inventory is not touched.
"""

from __future__ import annotations

import copy
import random
from typing import Any, Dict, List, Optional

from crypto_agility.orchestrator import InMemoryRecorder, Orchestrator
from crypto_agility.policy import SafetyPolicy
from crypto_agility.simulation import DigitalTwin, DigitalTwinExecutor, DigitalTwinTelemetry


def chaos_plan(twin: DigitalTwin, seed: int, intensity: float) -> List[Dict[str, str]]:
    rng = random.Random(seed)
    faults = []
    for name in sorted(twin.services):
        for profile in ("HYBRID_CAPABLE", "MIGRATED"):
            if rng.random() < intensity * 0.6:
                mode = rng.choice(["error", "error", "latency"])
                faults.append({"service": name, "profile": profile, "mode": mode})
    if not faults and twin.services:  # always at least one, so there is something to see
        faults.append({"service": rng.choice(sorted(twin.services)), "profile": "MIGRATED", "mode": "error"})
    return faults


def apply_chaos(twin: DigitalTwin, faults: List[Dict[str, str]], intensity: float, seed: int) -> DigitalTwin:
    t = copy.deepcopy(twin)
    for f in faults:
        t.services[f["service"]].hidden_faults[f["profile"]] = f["mode"]
    t.random_failure_scale = 0.3 * intensity
    t.rng = random.Random(seed)
    return t


async def run_chaos(base: DigitalTwin, planners: Dict[str, Any], seed: int, intensity: float,
                    policy: Optional[SafetyPolicy] = None, max_replans: int = 10) -> Dict[str, Any]:
    policy = policy or SafetyPolicy.load()
    faults = chaos_plan(base, seed, intensity)
    results = []
    for name, planner in planners.items():
        twin = apply_chaos(base, faults, intensity, seed)
        start = {n: s.profile for n, s in twin.services.items()}
        recorder = InMemoryRecorder()
        orch = Orchestrator(DigitalTwinExecutor(twin), DigitalTwinTelemetry(twin), recorder=recorder, policy=policy)

        def get_state(states, twin=twin, recorder=recorder):
            counts: Dict[str, int] = {}
            for rb in recorder.rollbacks:
                counts[rb["service"]] = counts.get(rb["service"], 0) + 1
            return twin.planning_state(states=states, rollback_counts=counts)

        loop = await orch.run_closed_loop(planner, get_state, refresh_inventory=twin.rediscover, max_replans=max_replans)
        results.append(
            {
                "planner": name,
                "success": bool(loop.success and twin.all_at("MIGRATED")),
                "loop": loop.model_dump(),
                "start_profiles": start,
                "final_profiles": {n: s.profile for n, s in twin.services.items()},
                "downtime_service_seconds": round(twin.degraded_seconds, 1),
                "simulated_seconds": round(twin.clock, 1),
                "events": recorder.events[-120:],
            }
        )
    return {"seed": seed, "intensity": intensity, "faults": faults, "results": results}
