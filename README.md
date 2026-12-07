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
| Insights | Real PQC TLS lab (Docker, OpenSSL 3.5: X25519MLKEM768 + ML-DSA-65), live migration replay, chaos mode, RL explainability, quantum (HNDL) risk dashboard, compliance PDF (FIPS 203/204/205, NIST IR 8547, CNSA 2.0) |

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

On Windows with Docker Desktop, double-click `Start Project.bat`. It builds and starts everything, then opens the dashboard.

Or run the dashboard, API and database in Docker:

```bash
docker compose up -d --build dashboard     # http://localhost:3000
```

If port 8000 is already in use, set `API_PORT` (for example `API_PORT=8001`).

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

In the dashboard: **Dependency Graph** (Scan Testbed), **Migration** (pick planner, optionally inject a fault or make the inventory stale, Run closed loop, watch the animated replay and read the timeline), **Chaos**, **Quantum Risk** (with the compliance PDF), **RL Insight**, **PDF Demo**. See `docs/insights.md`.

## Real post-quantum TLS lab (optional, needs Docker)

```bash
docker compose -f testbed/pqc/docker-compose.yml up -d --build
```

Five Alpine containers run OpenSSL 3.5, which has ML-KEM (FIPS 203) and ML-DSA (FIPS 204) built in. Four mirror the testbed services and follow their crypto profile; `POST /api/pqc-lab/verify` copies the inventory onto them and performs real TLS handshakes along every dependency (negotiated group, signature, latency), and `POST /api/pqc-lab/benchmark` benchmarks X25519 against X25519MLKEM768, MLKEM768, SecP384r1MLKEM1024 and MLKEM1024. Without Docker, everything else runs in simulation mode.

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
| `docs/insights.md` | PQC lab, replay, chaos mode, RL explainability, quantum risk model, compliance report |
| `docs/programming-concepts.md`, `docs/libraries.md` | Concepts and library choices |
| `docs/compatibility-engine.md`, `docs/crypto-profiles.md`, `docs/dependency-graph.md`, `docs/discovery-inventory.md`, `docs/testbed.md` | Module details from M2–M6 |

## Known limitations

- Prototype scale: one namespace, a 4-service testbed, RL limited to 8 services.
- Experiments and RL use the digital twin; telemetry there is synthetic.
- No authentication on the API; fault-injection endpoints are for demos (`ALLOW_FAULT_INJECTION=false` disables them).
- `MIGRATED` means "TLS 1.3 only, PQC-ready". The Kubernetes testbed does not negotiate a PQC key exchange in TLS itself (that depends on its OpenSSL build); the Docker PQC lab and the PDF demo do use real ML-KEM.
- Lab handshake latency is measured with `openssl s_client` inside a container, so it includes process start-up (measured separately and subtracted). Use it to compare groups, not as an absolute benchmark.
- The quantum risk score is a transparent model (Mosca's inequality, edge-level exposure) with editable assumptions, not a threat assessment. The compliance PDF is an engineering readiness report, not a certification.

## Future work (not implemented)

- Drive the Kubernetes testbed itself with PQC-enabled OpenSSL so the cluster (not only the Docker lab) negotiates X25519MLKEM768.
- CNSA 2.0 parameter sets (ML-KEM-1024, ML-DSA-87) as a fourth profile.
- Canary / percentage rollouts instead of whole-Deployment changes.
- Multi-namespace and multi-cluster planning.
- Action-masked training (MaskablePPO) and larger scenario families.
- Authentication and role-based access for the API and dashboard.
