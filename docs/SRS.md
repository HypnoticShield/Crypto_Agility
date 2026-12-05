# Software Requirements Specification (SRS)
## Crypto-Agility Orchestrator

Version 1.0 (M12). This document describes the prototype as implemented in this repository.

---

## 1. Introduction

The Crypto-Agility Orchestrator is a university research prototype for dependency-aware, closed-loop migration of the TLS/cryptographic configuration of interconnected microservices, from legacy cryptography towards hybrid and post-quantum-ready profiles.

It discovers services, models their call dependencies as a graph, checks every proposed change against a deterministic compatibility model, executes changes one service at a time, watches live telemetry, and rolls a change back when the service becomes unhealthy. It then re-plans and continues.

## 2. Purpose

- Show that crypto migration in a microservice system is an ordering problem: one wrong step (for example a server moving to TLS 1.3-only while a caller still speaks only TLS 1.2) breaks traffic.
- Provide a working prototype that plans a safe order, enforces safety gates, detects failures from telemetry and recovers automatically.
- Compare three planning strategies (static runbook, deterministic heuristic, reinforcement learning) on identical scenarios.
- Demonstrate the same idea on a single artefact: a PDF whose encryption moves from legacy to post-quantum protection.

## 3. Scope

In scope:
- Discovery of services in one Kubernetes namespace (`crypto-testbed`), with a built-in fallback testbed when no cluster is reachable.
- Inventory (system of record) in PostgreSQL (SQLite for tests).
- Dependency graph analysis with NetworkX.
- Compatibility Engine and an 11-state migration state machine.
- Manual, Heuristic and RL (PPO) planners behind one interface.
- Kubernetes executor (patches environment variables and a label on Deployments in the test namespace only).
- Prometheus telemetry adapter and a deterministic digital-twin simulation of the same testbed.
- Closed-loop orchestrator with safety policy, rollback and re-planning.
- Planner comparison experiments with CSV/JSON/SVG outputs.
- React dashboard and REST API.
- PDF encryption-migration demo.

Out of scope: production deployment, real private-key management, service meshes, implementing any cryptographic primitive, multi-cluster operation, authentication/authorisation of the API.

## 4. Definitions

| Term | Meaning |
|---|---|
| Crypto profile | A service's crypto capability: `LEGACY` (TLS 1.2 only, legacy ciphers), `HYBRID_CAPABLE` (TLS 1.2 and 1.3), `MIGRATED` (TLS 1.3 only, PQC-ready). |
| Profile ladder | `LEGACY → HYBRID_CAPABLE → MIGRATED`. Planners move one rung per step. |
| Dependency edge A → B | Service A calls service B (A is the client, B the server). |
| Compatibility Engine | Deterministic matrix deciding whether a client profile can talk to a server profile. Only LEGACY↔MIGRATED fails. |
| Safety Policy | YAML thresholds (error rate, latency increase, handshake failures) and preconditions (snapshot, telemetry) checked before and after every step. |
| Digital twin | In-process simulation of the testbed. It keeps the actual and the recorded profile of each service and produces deterministic telemetry. |
| Stale inventory | The inventory records a profile that differs from what is actually running. |
| Closed loop | Plan → execute → observe → roll back if unhealthy → rediscover → re-plan. |
| PQC / ML-KEM | Post-quantum cryptography; ML-KEM-768 is the NIST-standardised key-encapsulation mechanism (FIPS 203). |
| RL / PPO | Reinforcement learning; Proximal Policy Optimisation. |

## 5. Overall Description

A single FastAPI process (modular monolith) holds every module. The user works through the React dashboard or the REST API. The orchestrator talks to three external systems through adapters: PostgreSQL (inventory and history), the Kubernetes API (discovery and changes) and Prometheus (telemetry).

By default the system runs in `simulation` execution mode. Changes and telemetry then go to the digital twin instead of a cluster, so the whole loop can be demonstrated on a laptop with no cluster. Switching `EXECUTION_MODE=kubernetes` uses the same orchestrator code with the Kubernetes and Prometheus adapters.

## 6. Product Perspective

```text
React dashboard (Vite + Cytoscape)          scripts/demo.py
        │ HTTP/JSON                               │ HTTP/JSON
        ▼                                         ▼
FastAPI control plane (one process) ─────────────────────────────────┐
  discovery · inventory · graph · compatibility · state machine      │
  planners (manual/heuristic/rl) · orchestrator · safety policy      │
  executor adapter · telemetry adapter · experiments · pdf demo      │
        │ SQL            │ HTTPS (k8s API)        │ HTTP (PromQL)     │
        ▼                ▼                        ▼                   │
   PostgreSQL     Kubernetes: crypto-testbed   Prometheus ◀── /metrics of workloads
                  client-service → service-a → service-b, service-c (HTTPS between them)
```

The workload services are small FastAPI apps whose TLS behaviour is set by the `CRYPTO_PROFILE` environment variable. They expose `/health`, `/api` and Prometheus `/metrics`.

## 7. User Classes

| User | Needs |
|---|---|
| Student / researcher (primary) | Run the demo, explain each module, run experiments. |
| Platform engineer (simulated) | See inventory and graph, generate a plan, run a migration, inspect timeline and rollbacks. |
| Examiner / reviewer | Read docs, run tests, follow the deterministic demo. |

## 8. Functional Requirements

| ID | Requirement | Implemented in |
|---|---|---|
| FR-001 | The system shall expose `GET /health` reporting status and database connectivity. | `main.py` |
| FR-002 | The system shall load configuration from environment variables with validation. | `config.py` |
| FR-003 | The system shall persist services, endpoints, observations, dependencies, state history, plans, steps, telemetry snapshots, rollbacks, events and experiments. | `models.py`, `database.py` |
| FR-004 | The system shall discover workloads in the test namespace from the Kubernetes API, read their crypto profile and downstream dependencies, and fall back to the built-in testbed when no cluster is reachable. | `discovery.py`, `POST /api/discovery/trigger` |
| FR-005 | The system shall store discovery results idempotently in the inventory and list them. | `inventory.py`, `GET /api/inventory/services` |
| FR-006 | The system shall build a dependency graph, detect cycles, give a topological order, leaf-first migration candidates and upstream/downstream impact of a service. | `graph.py`, `GET /api/graph`, `/api/graph/impact/{id}` |
| FR-007 | The system shall decide pair compatibility and validate a proposed migration against all callers and dependencies, returning blockers. | `compatibility.py`, `/api/compatibility/*` |
| FR-008 | The system shall enforce the 11-state migration state machine and record every transition. | `state_machine.py`, `/api/services/{id}/transition` |
| FR-009 | The system shall generate migration plans with Manual, Heuristic and RL planners behind one interface, with a reason for every step. | `planning.py`, `rl/planner.py`, `POST /api/plans/generate` |
| FR-010 | The executor shall change only Deployments labelled `role=workload` in the test namespace, take a snapshot first, wait for rollout, and restore the snapshot on rollback. | `executor.py` |
| FR-011 | The system shall read error rate, p95 latency and TLS handshake failures per service from Prometheus. | `telemetry.py`, `GET /api/telemetry/{service}` |
| FR-012 | Before each step the system shall check compatibility, snapshot, telemetry availability and policy preconditions, and block the step if any fails. | `orchestrator.py`, `policy.py` |
| FR-013 | After each step the system shall compare observed telemetry with a baseline and roll back automatically if the verdict is UNHEALTHY or INCONCLUSIVE, then verify recovery. | `orchestrator.py` |
| FR-014 | After a rollback or block the system shall refresh the inventory and re-plan, up to a configurable number of re-plans. | `Orchestrator.run_closed_loop`, `POST /api/orchestrator/run` |
| FR-015 | The system shall record a timeline of events, telemetry snapshots and rollbacks per plan. | `DatabaseRecorder`, `GET /api/orchestrator/timeline`, `/plans` |
| FR-016 | The system shall offer a simulation mode (digital twin) that uses the same executor and telemetry interfaces. | `simulation.py` |
| FR-017 | The system shall support test-only fault injection and a stale-inventory scenario, both disabled when `ALLOW_FAULT_INJECTION=false`. | `routes_migration.py` |
| FR-018 | The system shall provide a Gymnasium environment and a trained PPO policy for migration sequencing; RL output shall be masked to compatibility-safe actions and still pass every orchestrator check. | `rl/` |
| FR-019 | The system shall compare planners on identical seeded scenarios and export CSV, JSON, SVG charts and a report. | `experiments.py`, `/api/experiments/run` |
| FR-020 | The dashboard shall show the dependency graph, run migrations with fault/stale toggles, show the timeline, run experiments and run the PDF demo. | `frontend/src` |
| FR-021 | The system shall demonstrate migrating a PDF's protection from RC4-128 + RSA key wrap, through AES-256 + RSA and hybrid wraps, to AES-256 + X25519/ML-KEM-768 wrap, using the same compatibility gate for readers. | `pdf_demo.py`, `/api/pdf-demo/*` |

## 9. Non-Functional Requirements

| ID | Requirement |
|---|---|
| NFR-001 | Maintainability: modular monolith; route handlers stay thin and delegate to domain modules. |
| NFR-002 | Testability: every module is testable with pytest without a cluster (fakes for Kubernetes, stub transport for Prometheus, digital twin). 234 tests pass. |
| NFR-003 | Safety: no step runs without a compatibility pass, snapshot and telemetry; the executor refuses any namespace other than the configured test namespace. |
| NFR-004 | Determinism: the heuristic planner, digital twin and experiments are seeded and reproducible. |
| NFR-005 | Explainability: every plan step has a reason; every decision is written to the timeline. |
| NFR-006 | Security hygiene: no real private keys or production credentials are stored; lab TLS certificates are throwaway; demo PDF keys live only in memory. |
| NFR-007 | Portability: runs on Linux/macOS with Python 3.11+; Docker images and Kubernetes manifests provided. |
| NFR-008 | Performance (prototype level): a plan for the 4-service testbed is generated in milliseconds; a 50-scenario, 3-planner experiment runs in about a minute on a laptop. |

## 10. External Interface Requirements

- **User interface**: React single-page app with tabs Dependency Graph, Migration, Experiments, PDF Demo (`frontend/`, dev server on port 5173, proxies `/api` to port 8000).
- **REST API**: FastAPI on port 8000, OpenAPI docs at `/docs`. Endpoint list in `docs/ipc.md`.
- **Kubernetes API**: via the official Python client (list Deployments/Services, read and patch Deployments).
- **Prometheus HTTP API**: `GET /api/v1/query` with PromQL.
- **Database**: PostgreSQL 16 via SQLAlchemy 2 / psycopg 3.
- **Workload services**: HTTPS between services with lab certificates; `/metrics` scraped by Prometheus.

## 11. Constraints

- Approved stack only (see `docs/libraries.md`). Two extra libraries (`cryptography`, `pypdf`) were added for the PDF demo at the project owner's request.
- No message brokers, service mesh, OpenTelemetry, Grafana or workflow engines.
- No cryptographic primitive is implemented in this project.
- The RL agent never calls Kubernetes; it only proposes sequences.
- One namespace, one cluster, prototype scale (up to 8 services for the RL environment).

## 12. Assumptions

- The TLS behaviour of a service is fully described by its `CRYPTO_PROFILE` environment variable.
- Changing that variable and rolling out the Deployment is how a service is migrated.
- Telemetry over a 30-second window is enough to judge a step on the testbed.
- The compatibility matrix (only LEGACY↔MIGRATED fails) represents the testbed's real TLS behaviour; this was checked with local processes (LEGACY→MIGRATED fails with an SSL error, HYBRID works).

## 13. Use Cases

**UC-1 Discover and inspect.** The user triggers discovery; the inventory and dependency graph show four LEGACY services and the leaf-first candidates.

**UC-2 Plan.** The user chooses a planner; the system returns ordered steps with reasons and lists anything it cannot plan.

**UC-3 Check a risky change.** The user asks whether service-b can jump to MIGRATED; the Compatibility Engine answers no and names the blocking caller.

**UC-4 Execute safely.** The user runs the closed loop. Each step passes the gates, is applied, observed and marked COMPLETED.

**UC-5 Detect and recover.** With a fault injected on service-b, telemetry shows a 50% error rate after its MIGRATED rollout. The system stops, rolls back, verifies recovery, re-plans and finishes.

**UC-6 Stale inventory.** The inventory wrongly says service-a is HYBRID. The rules pass, but telemetry catches handshake failures; the system rolls back, rediscovers and finishes.

**UC-7 Compare planners.** The user runs an experiment on N seeded scenarios and reads success rate, blocks, rollbacks, downtime and planning time per planner.

**UC-8 PDF migration.** The user runs the PDF demo; the document moves LEGACY → HYBRID → MIGRATED, the direct jump is blocked, and an old LEGACY reader is locked out of the final post-quantum version.

## 14. Acceptance Criteria

| # | Criterion | Evidence |
|---|---|---|
| AC-1 | All automated tests pass. | `pytest` → 234 passed |
| AC-2 | Heuristic plan for the testbed migrates every service to MIGRATED with no compatibility block and no downtime. | `test_healthy_migration_completes` |
| AC-3 | An unsafe step proposed by any planner is blocked before execution. | `test_rl_or_any_planner_cannot_bypass_checks`, `test_manual_baseline_is_blocked_by_compatibility_gate` |
| AC-4 | An injected fault is detected, rolled back, verified, and the loop finishes after re-planning. | `test_unhealthy_migration_is_detected_rolled_back_and_replanned` |
| AC-5 | Stale inventory is caught by telemetry. | `test_stale_inventory_failure_is_caught_by_telemetry` |
| AC-6 | Executor touches only the test namespace and only the profile variables. | `test_m8_executor_telemetry.py` |
| AC-7 | RL planner only proposes compatibility-safe steps. | `test_m10_rl.py` |
| AC-8 | Experiments are reproducible and export CSV/JSON/SVG. | `test_m11_experiments.py`, `experiments/results/` |
| AC-9 | PDF demo changes the PDF cipher and key wrap per profile, and who can open it matches the compatibility matrix. | `test_pdf_demo.py`, `examples/pdf_demo/` |
| AC-10 | The deterministic demo runs end to end. | `scripts/demo.py`, `examples/demo_output.txt` |
