"""
Gymnasium environment for crypto-migration sequencing (M10).

Episode: one scenario (a digital twin of N services). Each step the agent picks the next service
to move one rung up the profile ladder (LEGACY -> HYBRID_CAPABLE -> MIGRATED). The environment then
does what the real orchestrator does: compatibility check, apply, observe telemetry, roll back if
unhealthy. The episode ends when every service is MIGRATED or the step budget runs out.

Observation (compact, fixed size):
  for each of MAX_SERVICES slots (padded with zeros):
    present, profile rung/2, criticality/3, risk, dependency count/N, dependent count/N,
    dependencies ready (all >= HYBRID), next step compatible, rollbacks/3
  plus: fraction migrated, fraction of step budget used

Action: Discrete(MAX_SERVICES) = index of the service to migrate next.

Reward (transparent):
  +1    per rung of progress
  +5    when every service reaches MIGRATED
  -2    compatibility failure (unsafe step proposed; blocked, nothing changes)
  -3    migration failure that needed a rollback
  -0.02 per service-second of simulated downtime
  -0.5  invalid action (empty slot or service already done)
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import gymnasium as gym
import numpy as np
from gymnasium import spaces

from crypto_agility.compatibility import compatibility_engine
from crypto_agility.planning import CRITICALITY_RANK, PROFILE_LADDER, rung
from crypto_agility.policy import SafetyPolicy
from crypto_agility.simulation import DigitalTwin, generate_scenario

MAX_SERVICES = 8
FEATURES_PER_SERVICE = 9
TARGET = "MIGRATED"

REWARD_PROGRESS = 1.0
REWARD_DONE = 5.0
PENALTY_COMPAT = -2.0
PENALTY_ROLLBACK = -3.0
PENALTY_DOWNTIME_PER_SECOND = -0.02
PENALTY_INVALID = -0.5


class CryptoMigrationEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(
        self,
        scenario_seeds: Optional[List[int]] = None,
        max_steps: int = 40,
        policy: Optional[SafetyPolicy] = None,
    ):
        super().__init__()
        self.scenario_seeds = scenario_seeds or list(range(200))
        self.max_steps = max_steps
        self.policy = policy or SafetyPolicy(observation_window_seconds=30)
        self.observation_space = spaces.Box(0.0, 1.0, shape=(MAX_SERVICES * FEATURES_PER_SERVICE + 2,), dtype=np.float32)
        self.action_space = spaces.Discrete(MAX_SERVICES)
        self.twin: Optional[DigitalTwin] = None
        self.names: List[str] = []
        self.rollbacks: Dict[str, int] = {}
        self.steps = 0
        self.stats: Dict[str, float] = {}

    # -- helpers -----------------------------------------------------------------------
    def _recorded(self, name: str) -> str:
        return self.twin.recorded_profile(name)

    def _neighbours(self, name: str):
        callers = [{"name": s, "crypto_profile": self._recorded(s)} for s, t in self.twin.dependencies if t == name]
        targets = [{"name": t, "crypto_profile": self._recorded(t)} for s, t in self.twin.dependencies if s == name]
        return callers, targets

    def _next_profile(self, name: str) -> Optional[str]:
        r = rung(self._recorded(name))
        return PROFILE_LADDER[r + 1] if r < rung(TARGET) else None

    def step_is_safe(self, name: str) -> bool:
        nxt = self._next_profile(name)
        if nxt is None:
            return False
        callers, targets = self._neighbours(name)
        return compatibility_engine.validate_proposed_migration(name, self._recorded(name), nxt, callers, targets).is_safe

    def action_mask(self) -> np.ndarray:
        """True for actions the Compatibility Engine would accept (used to mask the policy at inference)."""
        mask = np.zeros(MAX_SERVICES, dtype=bool)
        for i, name in enumerate(self.names):
            mask[i] = self.step_is_safe(name)
        return mask

    def _obs(self) -> np.ndarray:
        n = max(len(self.names), 1)
        feats = np.zeros((MAX_SERVICES, FEATURES_PER_SERVICE), dtype=np.float32)
        for i, name in enumerate(self.names):
            svc = self.twin.services[name]
            deps = [t for s, t in self.twin.dependencies if s == name]
            dependents = [s for s, t in self.twin.dependencies if t == name]
            feats[i] = [
                1.0,
                rung(self._recorded(name)) / 2,
                CRITICALITY_RANK.get(svc.criticality, 1) / 3,
                svc.risk,
                len(deps) / n,
                len(dependents) / n,
                float(all(rung(self._recorded(t)) >= 1 for t in deps)),
                float(self.step_is_safe(name)),
                min(self.rollbacks.get(name, 0), 3) / 3,
            ]
        migrated = sum(1 for nm in self.names if self._recorded(nm) == TARGET) / n
        return np.concatenate([feats.flatten(), [migrated, min(self.steps / self.max_steps, 1.0)]]).astype(np.float32)

    # -- Gymnasium API ---------------------------------------------------------------------
    def reset(self, *, seed: Optional[int] = None, options: Optional[Dict[str, Any]] = None):
        super().reset(seed=seed)
        options = options or {}
        if "twin" in options:
            self.twin = options["twin"]
        else:
            scenario = options.get("scenario_seed")
            if scenario is None:
                scenario = int(self.np_random.choice(self.scenario_seeds))
            self.twin = generate_scenario(scenario)
        self.names = sorted(self.twin.services)
        if len(self.names) > MAX_SERVICES:
            raise ValueError(f"Scenario has {len(self.names)} services; the environment supports {MAX_SERVICES}.")
        self.rollbacks = {}
        self.steps = 0
        self.stats = {"compat_failures": 0, "rollbacks": 0, "invalid": 0, "progress": 0}
        return self._obs(), {"services": self.names}

    def step(self, action: int):
        self.steps += 1
        reward = 0.0
        info: Dict[str, Any] = {}
        degraded_before = self.twin.degraded_seconds

        if action >= len(self.names) or self._next_profile(self.names[action]) is None:
            reward += PENALTY_INVALID
            self.stats["invalid"] += 1
            info["event"] = "invalid"
        else:
            name = self.names[action]
            nxt = self._next_profile(name)
            if not self.step_is_safe(name):
                reward += PENALTY_COMPAT
                self.stats["compat_failures"] += 1
                info["event"] = "compatibility_failure"
            else:
                window = self.policy.observation_window_seconds
                svc = self.twin.services[name]
                before_profile, before_fault = svc.profile, svc.fault
                baseline = self.twin.sample(name, window)
                self.twin.set_profile(name, nxt)
                self.twin.advance(10 + window)
                assessment = self.policy.assess(baseline, self.twin.sample(name, window))
                if assessment.acceptable(self.policy):
                    reward += REWARD_PROGRESS
                    self.stats["progress"] += 1
                    info["event"] = "progress"
                else:
                    svc.profile, svc.fault = before_profile, before_fault
                    self.twin.advance(10 + window)
                    self.twin.rediscover()
                    self.rollbacks[name] = self.rollbacks.get(name, 0) + 1
                    self.stats["rollbacks"] += 1
                    reward += PENALTY_ROLLBACK
                    info["event"] = "rollback"

        reward += PENALTY_DOWNTIME_PER_SECOND * (self.twin.degraded_seconds - degraded_before)
        done = all(self._recorded(n) == TARGET for n in self.names) and self.twin.all_at(TARGET)
        if done:
            reward += REWARD_DONE
        truncated = not done and self.steps >= self.max_steps
        info.update(self.stats, downtime=self.twin.degraded_seconds)
        return self._obs(), float(reward), done, truncated, info
