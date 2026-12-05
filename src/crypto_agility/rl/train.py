"""
Train the M10 PPO policy on generated digital-twin scenarios.

    python -m crypto_agility.rl.train --timesteps 60000 --seed 7

Why PPO: the action space is small and discrete, episodes are short, and PPO is the stable,
well-documented on-policy default in Stable-Baselines3 (no replay-buffer tuning as with DQN).
Training scenarios use seeds 0-199; evaluation (M11) uses seeds >= 1000, so the policy is
always tested on scenarios it never saw.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from typing import Dict, List

import numpy as np

from crypto_agility.rl.env import CryptoMigrationEnv

TRAIN_SEEDS = list(range(200))
EVAL_SEEDS = list(range(1000, 1050))


def evaluate(model, seeds: List[int], masked: bool = True) -> Dict[str, float]:
    """Greedy rollout on each seed; with `masked` only compatibility-safe actions can be chosen."""
    from crypto_agility.rl.planner import RLPlanner

    planner = RLPlanner(model)
    totals = {"episodes": 0, "completed": 0, "reward": 0.0, "rollbacks": 0, "compat_failures": 0}
    for seed in seeds:
        env = CryptoMigrationEnv(scenario_seeds=[seed])
        obs, _ = env.reset(options={"scenario_seed": seed})
        done = truncated = False
        ep_reward = 0.0
        info: Dict = {}
        while not (done or truncated):
            if masked:
                mask = env.action_mask()
                if not mask.any():
                    break
                probs = planner.action_probabilities(obs)
                action = int(np.argmax(np.where(mask, probs, -1.0)))
            else:
                action = int(model.predict(obs, deterministic=True)[0])
            obs, r, done, truncated, info = env.step(action)
            ep_reward += r
        totals["episodes"] += 1
        totals["completed"] += int(done)
        totals["reward"] += ep_reward
        totals["rollbacks"] += info.get("rollbacks", 0)
        totals["compat_failures"] += info.get("compat_failures", 0)
    n = max(totals["episodes"], 1)
    return {
        "episodes": totals["episodes"],
        "completion_rate": totals["completed"] / n,
        "mean_reward": totals["reward"] / n,
        "mean_rollbacks": totals["rollbacks"] / n,
        "mean_compat_failures": totals["compat_failures"] / n,
    }


def train(timesteps: int = 60_000, seed: int = 7, out: str = "models/rl_planner_ppo.zip", verbose: int = 0):
    from stable_baselines3 import PPO
    from stable_baselines3.common.monitor import Monitor

    env = Monitor(CryptoMigrationEnv(scenario_seeds=TRAIN_SEEDS))
    env.reset(seed=seed)
    model = PPO("MlpPolicy", env, seed=seed, n_steps=1024, batch_size=128, learning_rate=3e-4,
                gamma=0.98, ent_coef=0.01, verbose=verbose, device="cpu")
    started = time.time()
    model.learn(total_timesteps=timesteps)
    duration = time.time() - started

    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    model.save(out)
    rewards = [float(r) for r in env.get_episode_rewards()]
    metrics = {
        "algorithm": "PPO (stable-baselines3, MlpPolicy)",
        "timesteps": timesteps,
        "seed": seed,
        "train_seconds": round(duration, 1),
        "train_scenarios": f"{TRAIN_SEEDS[0]}-{TRAIN_SEEDS[-1]}",
        "episodes": len(rewards),
        "mean_reward_first_100": float(np.mean(rewards[:100])) if rewards else None,
        "mean_reward_last_100": float(np.mean(rewards[-100:])) if rewards else None,
        "eval_unmasked": evaluate(model, EVAL_SEEDS, masked=False),
        "eval_masked": evaluate(model, EVAL_SEEDS, masked=True),
        "reward_curve": [float(np.mean(rewards[i:i + 50])) for i in range(0, len(rewards), 50)],
    }
    with open(os.path.splitext(out)[0] + "_metrics.json", "w") as fh:
        json.dump(metrics, fh, indent=2)
    return model, metrics


def main() -> None:
    p = argparse.ArgumentParser(description="Train the PPO migration-sequencing policy on the digital twin.")
    p.add_argument("--timesteps", type=int, default=60_000)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--out", default="models/rl_planner_ppo.zip")
    args = p.parse_args()
    _, metrics = train(args.timesteps, args.seed, args.out, verbose=0)
    summary = {k: v for k, v in metrics.items() if k != "reward_curve"}
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
