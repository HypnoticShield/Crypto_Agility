# Reinforcement Learning (M10) and Planner Comparison (M11)

## What the RL agent does

It learns **which service to migrate next**. It never touches Kubernetes. At planning time its choices are masked to steps the Compatibility Engine accepts; at execution time the orchestrator still checks every step (compatibility, snapshot, telemetry, safety policy) exactly as for any other planner.

## Environment (`rl/env.py`, Gymnasium)

- **Episode**: one generated digital-twin scenario (`generate_scenario(seed)`: 4–7 services in a layered DAG, mostly LEGACY, random criticality and risk, 20% chance of a one-shot hidden fault at MIGRATED, 30% chance of one stale inventory entry, small random failure rate scaled by risk).
- **Action**: `Discrete(8)`, the index of the service to move up one rung.
- **Observation** (74 floats in [0, 1]): for each of 8 slots: present, rung/2, criticality, risk, dependency count, dependent count, dependencies ready (all ≥ HYBRID), next step compatible, rollbacks; plus fraction migrated and fraction of step budget used.
- **Step**: the same sequence as the orchestrator: compatibility check, apply on the twin, observe 30 s of telemetry, assess with `SafetyPolicy`, roll back if not acceptable.
- **Reward**: +1 per rung, +5 when all services are MIGRATED, −2 compatibility failure, −3 rollback, −0.02 per service-second of degraded traffic, −0.5 invalid action.

## Training (`rl/train.py`)

```bash
pip install -r requirements-rl.txt
python -m crypto_agility.rl.train --timesteps 100000 --seed 7
```

PPO (Stable-Baselines3, `MlpPolicy`, n_steps 1024, batch 128, lr 3e-4, gamma 0.98, ent_coef 0.01, CPU).

Why PPO: small discrete action space, short episodes, and PPO is the stable on-policy default in SB3 with little tuning. DQN would need replay-buffer and exploration tuning; action-masked PPO (sb3-contrib) is outside the approved stack, so masking is applied at inference instead.

Training uses scenario seeds 0–199. Results of the committed model (`models/rl_planner_ppo.zip`, `models/rl_planner_ppo_metrics.json`):

| | Value |
|---|---|
| Timesteps / episodes | 100,000 / 7,583 |
| Mean episode reward, first 100 → last 100 | −10.3 → +8.2 |
| Held-out seeds 1000–1049, greedy, unmasked | 100% completion, 0 compatibility failures, 1.72 rollbacks/episode |
| Same, masked | identical |
| Training time | about 90 s on a laptop CPU |

The unmasked policy had already learned to avoid unsafe steps; the mask is kept as a guarantee, not a crutch.

## Planner comparison (`experiments.py`)

```bash
python -m crypto_agility.experiments --seeds 1000-1049 --out experiments/results
```

Each scenario seed is generated once per planner, so every planner faces identical services, dependencies, hidden faults and stale entries. Each run goes through the real `Orchestrator` with the twin adapters, `max_replans=3`.

Results on 50 held-out scenarios (`experiments/results/`):

| Planner | Success | Compat blocks | Rollbacks | Re-plans | Steps | Downtime (svc·s) | Completion (s) | Planning (ms) |
|---|---|---|---|---|---|---|---|---|
| manual | 2% | 3.74 | 0.22 | 2.98 | 0.52 | 8.8 | 400.0 | 0.09 |
| heuristic | 90% | 0.0 | 1.88 | 1.78 | 11.82 | 75.2 | 523.56 | 1.28 |
| rl | 94% | 0.0 | 1.68 | 1.62 | 11.66 | 67.2 | 519.15 | 9.92 |

How to read it honestly:

- **Manual** jumps straight to the target in alphabetical order. The compatibility gate blocks it almost immediately, which is why its downtime is low: it barely changes anything. Low downtime here means "did nothing", not "did well".
- **Heuristic vs RL**: both never propose an unsafe step. RL finished 2 more scenarios out of 50 and had slightly fewer rollbacks and less downtime. The gap is small, on one seed set, in a simulator, and should not be read as RL being clearly better. The heuristic is deterministic, explainable and about 8× faster to plan.
- Failures of heuristic and RL are scenarios where hidden faults, random failures and stale inventory used up the 3 allowed re-plans.
- Nothing in the runner special-cases a planner; the code that produced these numbers is in `experiments.py`.

## Limitations

- Trained and evaluated only on the digital twin; telemetry is synthetic and deterministic.
- Up to 8 services (fixed observation size).
- Target profile is always MIGRATED.
- Single training seed; no hyper-parameter search.
