# Inter-Process Communication (IPC)

The orchestrator is one process. Every other component is a separate process it talks to over the network. There is no message broker; all communication is synchronous request/response.

| From → To | Protocol | What travels | Code |
|---|---|---|---|
| Browser → API | HTTP/JSON (REST), via Vite proxy in dev | Requests to discover, plan, run, experiment, PDF demo | `frontend/src/*.tsx` |
| Demo script → API | HTTP/JSON | Same endpoints | `scripts/demo.py` (httpx) |
| API → PostgreSQL | PostgreSQL wire protocol (SQLAlchemy + psycopg) | Inventory, history, plans, events | `database.py`, `models.py` |
| API → Kubernetes API server | HTTPS REST (official client) | List/read Deployments and Services; strategic-merge PATCH of env vars and label | `discovery.py`, `executor.py` |
| Kubernetes → workload pods | Rolling update | New pod with new `CRYPTO_PROFILE` | (Kubernetes) |
| API → Prometheus | HTTP `GET /api/v1/query` (PromQL) | Error rate, p95 latency, handshake failures | `telemetry.py` |
| Prometheus → workloads | HTTPS scrape of `/metrics` | Counters and histograms | `testbed/k8s/06-prometheus.yaml` |
| client-service → service-a → service-b/c | HTTPS (mutual trust via lab CA) | `/api` calls; the TLS handshake is where incompatibility shows | `testbed/workload_service/main.py` |
| API → TLS probe | TCP + TLS handshake | Negotiated version/cipher | `discovery.py` |

In simulation mode, the Kubernetes and Prometheus hops are replaced by in-process method calls on the digital twin, through the same `Executor` and `TelemetryProvider` interfaces.

## REST endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Status and DB connectivity |
| POST | `/api/discovery/trigger?namespace=&persist=` | Run discovery, optionally store it |
| GET | `/api/inventory/services`, `/api/inventory/services/{id}` | Inventory |
| GET | `/api/graph`, `/api/graph/cytoscape`, `/api/graph/impact/{id}` | Dependency graph and impact |
| POST | `/api/compatibility/evaluate-pair` | Pair compatibility |
| POST | `/api/compatibility/validate-service/{id}` | Validate a proposed migration |
| POST | `/api/services/{id}/transition` | Manual state-machine transition |
| GET | `/api/planners` | List planners |
| POST | `/api/plans/generate` | Generate a plan (`planner`, `target_profile`) |
| GET | `/api/telemetry/{service}?window=&mode=` | Current telemetry |
| POST | `/api/orchestrator/run` | Closed loop (`planner`, `max_replans`, optional `fault`, `mode`) |
| GET | `/api/orchestrator/plans`, `/api/orchestrator/timeline` | Executed plans, events, telemetry, rollbacks |
| POST | `/api/simulation/reset` | Reset twin and inventory to all-LEGACY |
| POST | `/api/demo/stale-inventory` | Make the inventory wrong about one service |
| POST | `/api/experiments/run`, GET `/api/experiments` | Planner comparison |
| POST | `/api/pdf-demo/run`, GET `/api/pdf-demo/files/{name}` | PDF demo and downloads |

## Metrics exported by each workload

`http_requests_total`, `http_request_duration_seconds` (histogram), `downstream_requests_total{target,status}`, `tls_handshake_failures_total{target}`. The PromQL used is in `PrometheusTelemetry.queries()`.
