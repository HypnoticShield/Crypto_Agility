# Programming Concepts Demonstrated

| Concept | Where | How |
|---|---|---|
| Separation of concerns / modular monolith | `src/crypto_agility/*` | One module per responsibility; routes only translate HTTP to domain calls. |
| Dependency injection | `get_db()`, `Orchestrator(executor, telemetry, recorder, policy)` | Collaborators are passed in, so tests swap them for fakes. |
| Strategy pattern | `Planner` protocol: `ManualPlanner`, `HeuristicPlanner`, `RLPlanner` | The orchestrator and experiments work with any planner. |
| Adapter pattern | `Executor` (Kubernetes / twin), `TelemetryProvider` (Prometheus / twin), `Recorder` (DB / memory) | Same loop against a cluster or a simulator. |
| Structural typing | `typing.Protocol` for the interfaces above | No inheritance needed. |
| Finite state machine | `state_machine.py` | 11 states, explicit allowed transitions, exception on illegal moves, audit history. |
| Graph algorithms | `graph.py`, `planning.py` | Topological order, cycles/SCCs, ancestors for blast radius, leaf-first readiness. |
| Greedy algorithm with tie-break key | `HeuristicPlanner` | Sort key `(rung, criticality, rollbacks, risk, blast radius, name)` gives a deterministic, explainable order. |
| Closed-loop control | `Orchestrator.run_closed_loop` | Act, measure, compare to a baseline, correct (rollback), re-plan. |
| Simulation / digital twin | `simulation.py` | Deterministic model of actual vs recorded state; seeded scenario generator. |
| Reinforcement learning | `rl/` | Gymnasium env, reward shaping, PPO, action masking at inference. |
| Async I/O | executor, telemetry, orchestrator | `async`/`await`; blocking Kubernetes calls moved to threads with `asyncio.to_thread`. |
| Validation and type safety | Pydantic models everywhere | Bad requests rejected at the edge (422). |
| Defensive design / least privilege | `KubernetesExecutor` | Only the configured namespace, only `role=workload` Deployments, only two env vars and one label. |
| Reproducible experiments | `experiments.py` | Seeds, identical scenarios per planner, CSV/JSON export. |
| Envelope encryption and hybrid KEM | `pdf_demo.py` | Random document key; key wrapped per reader; X25519 + ML-KEM-768 secrets combined with HKDF. |
| Test doubles | `tests/fakes.py`, `httpx.MockTransport`, twin | Unit tests without a cluster. |
