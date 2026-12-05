# M11 experiment results

Scenarios: seeds 1000-1049 (50 generated digital-twin scenarios, never used in RL training).
Every planner ran through the same Orchestrator, Compatibility Engine and Safety Policy.

| Planner | Success | Compat blocks | Rollbacks | Re-plans | Steps | Downtime (svc·s) | Completion (s) | Planning (ms) |
|---|---|---|---|---|---|---|---|---|
| manual | 2% | 3.74 | 0.22 | 2.98 | 0.52 | 8.8 | 400.0 | 0.09 |
| heuristic | 90% | 0.0 | 1.88 | 1.78 | 11.82 | 75.2 | 523.56 | 1.28 |
| rl | 94% | 0.0 | 1.68 | 1.62 | 11.66 | 67.2 | 519.15 | 9.92 |

Values are means per scenario. Completion time is simulated time and only counts successful runs.
Results come from the digital twin, not a live cluster; see docs/rl.md for limitations.
