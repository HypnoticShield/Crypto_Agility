"""
RLPlanner (M10): the trained PPO policy behind the common Planner interface.

It only PROPOSES a sequence. At planning time the policy's action probabilities are masked so
only steps the Compatibility Engine accepts can be chosen; at execution time the orchestrator
still re-checks every step with the Compatibility Engine and the Safety Policy. The RL agent
never touches Kubernetes.
"""

from __future__ import annotations

import os
from typing import Optional

import numpy as np

from crypto_agility.config import settings
from crypto_agility.planning import MigrationPlan, MigrationStep, PlanningState
from crypto_agility.rl.env import MAX_SERVICES, TARGET, CryptoMigrationEnv
from crypto_agility.simulation import DigitalTwin


class RLPlanner:
    name = "rl"

    def __init__(self, model):
        self.model = model

    @classmethod
    def load(cls, path: str) -> "RLPlanner":
        from stable_baselines3 import PPO

        if not os.path.exists(path):
            raise FileNotFoundError(f"No trained RL model at '{path}'. Train one with: python -m crypto_agility.rl.train")
        return cls(PPO.load(path, device="cpu"))

    @classmethod
    def load_default(cls) -> "RLPlanner":
        return cls.load(settings.RL_MODEL_PATH)

    def action_probabilities(self, obs: np.ndarray) -> np.ndarray:
        import torch

        obs_t, _ = self.model.policy.obs_to_tensor(obs)
        with torch.no_grad():
            dist = self.model.policy.get_distribution(obs_t)
        return dist.distribution.probs.cpu().numpy()[0]

    def generate_plan(self, state: PlanningState) -> MigrationPlan:
        if len(state.services) > MAX_SERVICES:
            raise ValueError(f"RLPlanner supports up to {MAX_SERVICES} services.")
        plan = MigrationPlan(planner=self.name, target_profile=state.target_profile)
        if state.target_profile.upper() != TARGET:
            plan.warnings.append("RL policy was trained for MIGRATED; planning towards MIGRATED.")

        # Plan inside a private copy of the inventory view (no hidden faults: the planner cannot know them)
        twin = DigitalTwin.from_planning_state(state)
        env = CryptoMigrationEnv(max_steps=4 * MAX_SERVICES)
        obs, _ = env.reset(options={"twin": twin})
        env.rollbacks = {s.name: s.rollback_count for s in state.services}
        skip = {s.name for s in state.services if s.migration_state.upper() in {"FAILED", "ROLLBACK_PENDING", "ROLLING_BACK"}}

        for _ in range(2 * len(env.names)):
            mask = env.action_mask()
            for i, n in enumerate(env.names):
                if n in skip:
                    mask[i] = False
            if not mask.any():
                break
            probs = self.action_probabilities(obs)
            masked = np.where(mask, probs, -1.0)
            action = int(np.argmax(masked))
            name = env.names[action]
            current = env._recorded(name)
            nxt = env._next_profile(name)
            plan.steps.append(
                MigrationStep(
                    order=len(plan.steps) + 1,
                    service=name,
                    from_profile=current,
                    to_profile=nxt,
                    reason=(
                        f"RL policy chose {name} ({current} -> {nxt}) with probability {probs[action]:.2f} "
                        f"among {int(mask.sum())} compatibility-safe candidate(s)."
                    ),
                )
            )
            obs, _, done, _, _ = env.step(action)
            if done:
                break

        for s in state.services:
            if env._recorded(s.name) != TARGET and s.name not in {st.service for st in plan.steps if st.to_profile == TARGET}:
                plan.unplanned[s.name] = "no compatibility-safe step available to the RL policy"
        return plan


def try_load_default() -> Optional[RLPlanner]:
    try:
        return RLPlanner.load_default()
    except Exception:
        return None
