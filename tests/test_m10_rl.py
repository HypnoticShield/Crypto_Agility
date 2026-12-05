"""M10: Gymnasium environment and RL planner (skipped when the optional RL extras are missing)."""

import numpy as np
import pytest

pytest.importorskip("gymnasium")
pytest.importorskip("stable_baselines3")

from crypto_agility.planning import PlanningState, ServiceNode  # noqa: E402
from crypto_agility.rl.env import (  # noqa: E402
    MAX_SERVICES,
    PENALTY_COMPAT,
    PENALTY_INVALID,
    CryptoMigrationEnv,
)
from crypto_agility.rl.planner import RLPlanner  # noqa: E402
from crypto_agility.simulation import DigitalTwin  # noqa: E402
from tests.test_m7_planning import replay_is_safe, testbed_state  # noqa: E402


def test_reset_gives_fixed_size_observation():
    env = CryptoMigrationEnv()
    obs, info = env.reset(seed=0, options={"scenario_seed": 3})
    assert obs.shape == env.observation_space.shape
    assert env.observation_space.contains(obs)
    assert 4 <= len(info["services"]) <= MAX_SERVICES


def test_same_seed_same_episode():
    def rollout():
        env = CryptoMigrationEnv()
        obs, _ = env.reset(options={"scenario_seed": 11})
        trace = [obs]
        for a in [0, 1, 2, 0, 3, 1]:
            obs, r, d, t, _ = env.step(a)
            trace.append(np.append(obs, r))
        return trace

    a, b = rollout(), rollout()
    assert all(np.array_equal(x, y) for x, y in zip(a, b))


def test_invalid_and_unsafe_actions_are_penalised():
    env = CryptoMigrationEnv()
    env.reset(options={"twin": DigitalTwin.testbed()})
    _, r, _, _, info = env.step(MAX_SERVICES - 1)  # empty slot
    assert r == PENALTY_INVALID and info["event"] == "invalid"
    # service-b is LEGACY and called by service-a (LEGACY): moving it up one rung is safe,
    # but after it reaches HYBRID a jump of service-b to MIGRATED would break service-a.
    names = env.names
    b = names.index("service-b")
    _, r, _, _, info = env.step(b)
    assert info["event"] == "progress"
    _, r, _, _, info = env.step(b)
    assert info["event"] == "compatibility_failure" and r == PENALTY_COMPAT
    assert env.twin.services["service-b"].profile == "HYBRID_CAPABLE"


def test_action_mask_matches_compatibility_engine():
    env = CryptoMigrationEnv()
    env.reset(options={"twin": DigitalTwin.testbed()})
    mask = env.action_mask()
    assert mask[: len(env.names)].all()  # every LEGACY -> HYBRID step is safe at the start
    assert not mask[len(env.names):].any()


def test_episode_completes_with_masked_greedy_policy():
    env = CryptoMigrationEnv()
    env.reset(options={"twin": DigitalTwin.testbed()})
    done = False
    for _ in range(40):
        mask = env.action_mask()
        _, _, done, truncated, _ = env.step(int(np.argmax(mask)))
        if done or truncated:
            break
    assert done and env.twin.all_at("MIGRATED")


@pytest.fixture(scope="module")
def tiny_planner():
    from stable_baselines3 import PPO

    model = PPO("MlpPolicy", CryptoMigrationEnv(scenario_seeds=list(range(5))), seed=0, n_steps=64, batch_size=32, device="cpu")
    model.learn(total_timesteps=128)
    return RLPlanner(model)


def test_rl_planner_uses_common_interface_and_only_proposes_safe_steps(tiny_planner):
    """Even an almost untrained policy only proposes compatibility-safe steps (masking)."""
    state = testbed_state()
    plan = tiny_planner.generate_plan(state)
    assert plan.planner == "rl"
    assert plan.steps and replay_is_safe(state, plan)
    finals = {}
    for s in plan.steps:
        finals[s.service] = s.to_profile
    assert set(finals.values()) == {"MIGRATED"} and not plan.unplanned


def test_rl_planner_skips_failed_services(tiny_planner):
    state = testbed_state(**{"service-c": {"migration_state": "FAILED"}})
    plan = tiny_planner.generate_plan(state)
    assert all(s.service != "service-c" for s in plan.steps)
    assert "service-c" in plan.unplanned


def test_rl_planner_rejects_too_many_services(tiny_planner):
    services = [ServiceNode(name=f"s{i}") for i in range(MAX_SERVICES + 1)]
    with pytest.raises(ValueError):
        tiny_planner.generate_plan(PlanningState(services=services, dependencies=[]))


def test_missing_model_file_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        RLPlanner.load(str(tmp_path / "nope.zip"))
