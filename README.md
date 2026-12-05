# Crypto-Agility Orchestrator

University research prototype for **dependency-aware, closed-loop migration of TLS/cryptographic configuration across microservices**, from legacy crypto (TLS 1.2, RSA) through hybrid to post-quantum-ready (TLS 1.3 only).

It discovers services, builds their dependency graph, plans a safe migration order, applies one change at a time, watches telemetry, rolls back automatically when a service gets worse, and re-plans. Three planners (static runbook, heuristic, reinforcement learning) can be compared on identical scenarios. A separate demo applies the same idea to the encryption of a PDF file.

```text
client-service ──▶ service-a ──▶ service-b
                        └─────▶ service-c        (A ──▶ B : A calls B over HTTPS)

LEGACY ──▶ HYBRID_CAPABLE ──▶ MIGRATED           (one rung per step; only LEGACY↔MIGRATED cannot talk)
```

## What is implemented

| Milestone | Feature |
|---|---|
| M1–M2 | FastAPI control plane, config, PostgreSQL; TLS workload testbed with `LEGACY` / `HYBRID_CAPABLE` / `MIGRATED` profiles |
| M3–M4 | Discovery (Kubernetes API, TLS probe, fallback testbed), inventory, NetworkX dependency graph, React + Cytoscape graph view |
| M5–M6 | Compatibility Engine (deterministic matrix) and 11-state migration state machine |
| M7 | Manual and Heuristic planners behind a common `Planner` interface |
| M8 | Kubernetes executor (namespace-restricted, snapshot/rollback) and Prometheus telemetry adapter |
| M9 | Closed-loop orchestrator: safety policy, telemetry verdicts, automatic rollback, rediscovery, re-planning; digital-twin simulation mode |
| M10 | Gymnasium environment, PPO training, masked RL planner |
| M11 | Planner comparison experiments (CSV, JSON, SVG charts, report) |
| M12 | Documentation, SRS, deterministic demo script |
| Demo | PDF encryption migration: RC4 + RSA → AES-256 + RSA/hybrid → AES-256 + X25519/ML-KEM-768 |

## Quick start (laptop, no cluster needed)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-rl.txt        # optional: RL planner (PyTorch, Gymnasium, SB3)

pytest                                     # 234 tests

# API (SQLite is fine for a demo; use PostgreSQL via docker compose otherwise)
export DATABASE_URL=sqlite:///./demo.db
PYTHONPATH=src uvicorn crypto_agility.main:app --port 8000

# Dashboard (second terminal)
cd frontend && npm install && npm run dev  # http://localhost:5173
```

The default `EXECUTION_MODE=simulation` runs migrations on a digital twin of the testbed, so every feature works without Kubernetes. API docs: http://localhost:8000/docs.

With PostgreSQL instead of SQLite:

```bash
docker compose up -d orchestrator-db
export DATABASE_URL=postgresql+psycopg://postgres:postgrespassword@localhost:5432/crypto_agility
```

## Demo

```bash
python scripts/demo.py           # with the API running; --pause to step through
```

It runs: health → discovery → inventory → graph → plan → compatibility decision → execute with an injected fault → telemetry → detection → rollback → recovery → stale-inventory case → timeline → planner comparison → PDF encryption migration. Expected output: `examples/demo_output.txt`.

In the dashboard: **Dependency Graph** (Scan Testbed), **Migration** (pick planner, optionally inject a fault or make the inventory stale, Run closed loop, read the timeline), **Experiments**, **PDF Demo**.

PDF demo on its own:

```bash
PYTHONPATH=src python -m crypto_agility.pdf_demo --out pdf_demo_output --reveal-passwords
PYTHONPATH=src python -m crypto_agility.pdf_demo --input my.pdf --out pdf_demo_output
```

## RL and experiments

```bash
PYTHONPATH=src python -m crypto_agility.rl.train --timesteps 100000      # writes models/rl_planner_ppo.zip
PYTHONPATH=src python -m crypto_agility.experiments --seeds 1000-1049    # writes experiments/results/
```

A trained model and 50-scenario results are committed. See `docs/rl.md` for how to read them.

## Real Kubernetes testbed (optional)

```bash
docker build -t crypto-testbed-workload:latest -f testbed/workload_service/Dockerfile .
kubectl apply -f testbed/k8s/00-namespace.yaml
sh testbed/k8s/05-lab-tls-secret.sh            # throwaway lab certificates
kubectl apply -f testbed/k8s/
kubectl -n crypto-testbed port-forward svc/prometheus 9090:9090 &
EXECUTION_MODE=kubernetes PYTHONPATH=src uvicorn crypto_agility.main:app --port 8000
```

The Kubernetes mode is covered by unit tests against a fake API; it has not been run against a live cluster in the development environment.

## Documentation

| File | Content |
|---|---|
| `docs/SRS.md` | Requirements (FR/NFR), use cases, acceptance criteria |
| `docs/architecture.md` | Modules, step flow, execution modes |
| `docs/ipc.md` | How processes talk; full endpoint list |
| `docs/database.md` | Tables |
| `docs/testing.md` | Test suite and results |
| `docs/rl.md` | RL environment, training, planner comparison |
| `docs/pdf-demo.md` | PDF encryption migration |
| `docs/programming-concepts.md`, `docs/libraries.md` | Concepts and library choices |
| `docs/compatibility-engine.md`, `docs/crypto-profiles.md`, `docs/dependency-graph.md`, `docs/discovery-inventory.md`, `docs/testbed.md` | Module details from M2–M6 |

## Known limitations

- Prototype scale: one namespace, a 4-service testbed, RL limited to 8 services.
- Experiments and RL use the digital twin; telemetry there is synthetic.
- No authentication on the API; fault-injection endpoints are for demos (`ALLOW_FAULT_INJECTION=false` disables them).
- `MIGRATED` means "TLS 1.3 only, PQC-ready"; the testbed does not negotiate a PQC key exchange in TLS itself (that depends on the OpenSSL build). The PDF demo does use real ML-KEM-768.

## Future work (not implemented)

- Live end-to-end run on a cluster with PQC-enabled OpenSSL (e.g. X25519MLKEM768 groups).
- Canary / percentage rollouts instead of whole-Deployment changes.
- Multi-namespace and multi-cluster planning.
- Action-masked training (MaskablePPO) and larger scenario families.
- Authentication and role-based access for the API and dashboard.
