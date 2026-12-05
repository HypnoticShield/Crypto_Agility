# Architecture

## Style

A **modular monolith**: one FastAPI process, one Python package (`src/crypto_agility`), with clear module boundaries. External systems sit behind adapters, so the same orchestration code runs against a real cluster or the digital twin.

```text
                 React dashboard / scripts/demo.py
                               │ REST (JSON)
┌──────────────────────────────▼───────────────────────────────────────┐
│ main.py (M1–M6 routes)        routes_migration.py (M7–M11, demos)    │  thin HTTP layer
├──────────────────────────────────────────────────────────────────────┤
│ discovery ─▶ inventory ─▶ graph                                      │
│ compatibility · state_machine · policy                               │  domain
│ planning (Manual, Heuristic) · rl/ (env, PPO planner)                │
│ orchestrator (closed loop) · experiments · pdf_demo                  │
├──────────────────────────────────────────────────────────────────────┤
│ Executor:  KubernetesExecutor | DigitalTwinExecutor                  │  adapters
│ Telemetry: PrometheusTelemetry | DigitalTwinTelemetry                │
│ Recorder:  DatabaseRecorder | InMemoryRecorder                       │
└──────┬──────────────────┬───────────────────────┬────────────────────┘
       │ SQLAlchemy       │ kubernetes client     │ HTTP PromQL
   PostgreSQL       Kubernetes API            Prometheus
```

## Modules

| Module | Milestone | Responsibility |
|---|---|---|
| `config.py` | M1 | Pydantic settings from env vars (`DATABASE_URL`, `EXECUTION_MODE`, `TESTBED_NAMESPACE`, `PROMETHEUS_URL`, `SAFETY_POLICY_PATH`, `ALLOW_FAULT_INJECTION`, `RL_MODEL_PATH`, ...). |
| `database.py`, `models.py` | M1, M3, M7–M11 | Engine, sessions (`get_db`), ORM tables (see `database.md`). |
| `schemas.py` | M1–M6 | Pydantic request/response contracts. |
| `discovery.py` | M3 | Reads Deployments/Services, `crypto.agility/*` labels, `CRYPTO_PROFILE`, `DOWNSTREAM_URLS`; TLS probing; fallback testbed. |
| `inventory.py` | M3 | Idempotent sync of a discovery report into the database. |
| `graph.py` | M4 | NetworkX DiGraph: cycles, topological order, impact, leaf-first candidates, Cytoscape JSON. |
| `compatibility.py` | M6 | Deterministic profile matrix; `evaluate_pair`, `validate_proposed_migration`. |
| `state_machine.py` | M6 | 11 states, allowed transitions, `InvalidStateTransitionError`, history. |
| `planning.py` | M7 | `Planner` protocol; `ManualPlanner`, `HeuristicPlanner`; `planning_state_from_db`. |
| `executor.py` | M8 | `Executor` protocol; `KubernetesExecutor` (namespace guard, snapshot, patch, rollout wait, rollback). |
| `telemetry.py` | M8 | `TelemetryProvider` protocol; `PrometheusTelemetry` (PromQL). |
| `policy.py` | M9 | `SafetyPolicy` from `config/safety_policy.yaml`; preconditions; HEALTHY/UNHEALTHY/INCONCLUSIVE. |
| `simulation.py` | M9 | `DigitalTwin`, twin executor/telemetry, `generate_scenario(seed)`. |
| `orchestrator.py` | M9 | `execute_plan` (one plan, all gates) and `run_closed_loop` (re-plan loop); recorders. |
| `rl/env.py`, `rl/train.py`, `rl/planner.py` | M10 | Gymnasium env, PPO training, masked `RLPlanner`. |
| `experiments.py` | M11 | Planner comparison runner and outputs. |
| `pdf_demo.py` | Demo | PDF encryption and key-envelope migration. |

## One migration step (orchestrator)

```text
PLANNED → VALIDATING ─ compatibility ✓ ─ executor.validate ✓ ─ snapshot ✓ ─ telemetry available ✓ ─ policy preconditions ✓
        └─ any ✗ → BLOCKED (stop the plan)
baseline telemetry → MIGRATING (apply, wait for rollout) → MONITORING (wait window, observe, assess)
   HEALTHY → COMPLETED (next step)
   UNHEALTHY / INCONCLUSIVE → FAILED → ROLLBACK_PENDING → ROLLING_BACK → restore snapshot → verify → ROLLED_BACK
```

After ROLLED_BACK or BLOCKED, `run_closed_loop` refreshes the inventory (rediscovery), asks the planner again with updated state and rollback counts, and continues, up to `max_replans` times.

## Execution modes

| Mode | Executor | Telemetry | When |
|---|---|---|---|
| `simulation` (default) | `DigitalTwinExecutor` | `DigitalTwinTelemetry` | Laptop demo, tests, experiments, RL training. |
| `kubernetes` | `KubernetesExecutor` | `PrometheusTelemetry` | Real testbed in `crypto-testbed` with Prometheus (`testbed/k8s/`). |

The kubernetes mode is unit-tested against a fake Kubernetes API and a stubbed Prometheus. It was not run end to end against a live cluster in the development container (no nested Kubernetes available there).

## Design decisions

- **Adapters over conditionals**: the orchestrator never checks the mode; it receives an executor and a telemetry provider.
- **Planners only propose**: no planner, including RL, can apply anything. The orchestrator re-checks every step.
- **One rung per step**: the ladder guarantees there is always a compatible intermediate state (HYBRID talks to both sides).
- **Telemetry is the final judge**: rules can be wrong (stale inventory); observed error rate and handshake failures decide.
