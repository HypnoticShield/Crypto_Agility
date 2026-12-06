"""
RL explainability: why the PPO planner picked each step.

For every decision we record the policy's raw action probabilities over all services, which of
them the Compatibility Engine allowed (the mask), the critic's value estimate of the state, and
the reward the environment returned for the chosen step. The same scenario is then replayed with
a plain topological-sort baseline (leaves first, everyone to HYBRID_CAPABLE, then everyone to
MIGRATED) and with the heuristic planner, so the three sequences and their total rewards can be
compared side by side.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import networkx as nx
import numpy as np

from crypto_agility.planning import HeuristicPlanner, PlanningState
from crypto_agility.rl.env import MAX_SERVICES, CryptoMigrationEnv
from crypto_agility.rl.planner import RLPlanner
from crypto_agility.simulation import DigitalTwin


def _env_for(state: PlanningState) -> CryptoMigrationEnv:
    env = CryptoMigrationEnv(max_steps=4 * MAX_SERVICES)
    env.reset(options={"twin": DigitalTwin.from_planning_state(state)})
    env.rollbacks = {s.name: s.rollback_count for s in state.services}
    return env


def topological_sequence(state: PlanningState) -> List[str]:
    """Baseline: reverse topological order (dependencies before callers), two passes."""
    G = state.graph()
    try:
        order = list(reversed(list(nx.topological_sort(G))))
    except nx.NetworkXUnfeasible:  # cycles: fall back to name order
        order = sorted(G.nodes)
    return order + order


def score_sequence(state: PlanningState, sequence: List[str]) -> Dict[str, Any]:
    """Replays a sequence of service names in the environment and reports what happened."""
    env = _env_for(state)
    steps = []
    total = 0.0
    for name in sequence:
        if name not in env.names or env._next_profile(name) is None:
            continue
        before = env._recorded(name)
        _, reward, done, truncated, info = env.step(env.names.index(name))
        total += reward
        steps.append({"service": name, "from": before, "to": env._recorded(name), "reward": round(reward, 2), "event": info.get("event")})
        if done or truncated:
            break
    finished = all(env._recorded(n) == "MIGRATED" for n in env.names)
    return {"steps": steps, "total_reward": round(total, 2), "finished": finished, "stats": dict(env.stats)}


def explain(planner: RLPlanner, state: PlanningState) -> Dict[str, Any]:
    import torch

    env = _env_for(state)
    obs = env._obs()
    skip = {s.name for s in state.services if s.migration_state.upper() in {"FAILED", "ROLLBACK_PENDING", "ROLLING_BACK"}}
    decisions: List[Dict[str, Any]] = []
    total = 0.0
    for _ in range(2 * len(env.names)):
        mask = env.action_mask()
        for i, n in enumerate(env.names):
            if n in skip:
                mask[i] = False
        if not mask.any():
            break
        probs = planner.action_probabilities(obs)
        obs_t, _ = planner.model.policy.obs_to_tensor(obs)
        with torch.no_grad():
            value = float(planner.model.policy.predict_values(obs_t).cpu().numpy().ravel()[0])
        allowed = np.where(mask, probs, 0.0)
        renorm = allowed / allowed.sum() if allowed.sum() > 0 else allowed
        action = int(np.argmax(np.where(mask, probs, -1.0)))
        name = env.names[action]
        before = env._recorded(name)
        candidates = []
        for i, n in enumerate(env.names):
            nxt = env._next_profile(n)
            candidates.append(
                {
                    "service": n,
                    "profile": env._recorded(n),
                    "next_profile": nxt,
                    "probability": round(float(probs[i]), 4),
                    "masked_probability": round(float(renorm[i]), 4),
                    "allowed": bool(mask[i]),
                    "why_blocked": None if mask[i] else ("already at target" if nxt is None else "unsafe: would break a TLS edge"),
                }
            )
        obs, reward, done, truncated, info = env.step(action)
        total += reward
        decisions.append(
            {
                "step": len(decisions) + 1,
                "chosen": name,
                "from": before,
                "to": env._recorded(name),
                "probability": round(float(probs[action]), 4),
                "masked_probability": round(float(renorm[action]), 4),
                "probability_mass_blocked": round(float(probs[~mask].sum()), 4),
                "value_estimate": round(value, 3),
                "reward": round(float(reward), 2),
                "event": info.get("event"),
                "candidates": candidates,
            }
        )
        if done or truncated:
            break

    rl_sequence = [d["chosen"] for d in decisions]
    topo = score_sequence(state, topological_sequence(state))
    heuristic_plan = HeuristicPlanner().generate_plan(state)
    heuristic = score_sequence(state, [s.service for s in heuristic_plan.steps])

    def agreement(a: List[str], b: List[str]) -> float:
        n = min(len(a), len(b))
        return round(100 * sum(1 for i in range(n) if a[i] == b[i]) / n, 1) if n else 0.0

    return {
        "services": env.names,
        "decisions": decisions,
        "rl": {"sequence": rl_sequence, "total_reward": round(total, 2), "finished": all(env._recorded(n) == "MIGRATED" for n in env.names)},
        "topological": {**topo, "sequence": [s["service"] for s in topo["steps"]], "agreement_with_rl": agreement(rl_sequence, [s["service"] for s in topo["steps"]])},
        "heuristic": {**heuristic, "sequence": [s["service"] for s in heuristic["steps"]], "agreement_with_rl": agreement(rl_sequence, [s["service"] for s in heuristic["steps"]])},
        "reward_model": {
            "progress": 1.0,
            "all_migrated_bonus": 5.0,
            "compatibility_failure": -2.0,
            "rollback": -3.0,
            "downtime_per_service_second": -0.02,
            "invalid_action": -0.5,
        },
    }


def try_explain(state: PlanningState) -> Optional[Dict[str, Any]]:
    return explain(RLPlanner.load_default(), state)
