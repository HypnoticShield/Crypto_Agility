# Libraries and Why They Were Chosen

| Library / tool | Role | Why |
|---|---|---|
| FastAPI + Uvicorn | REST API, workload services | Type-hinted routes, automatic OpenAPI at `/docs`, dependency injection, async support. |
| Pydantic / pydantic-settings | Settings, API contracts, plan/step/telemetry models | Validation at the boundary; env-var config with types. |
| SQLAlchemy 2 + psycopg 3 | ORM and PostgreSQL driver | Standard Python ORM; SQLite in tests with no code change. |
| PostgreSQL 16 | System of record | Reliable relational store with JSON columns for metrics and summaries. |
| NetworkX | Dependency graph | Cycle detection, topological sort, ancestors/descendants, SCCs without writing graph algorithms. |
| kubernetes (official client) | Discovery and executor | Supported API client; strategic-merge patch; easy to fake in tests. |
| Python `ssl` / OpenSSL | Workload TLS profiles and probing | Real TLS version/cipher enforcement per profile. |
| prometheus-client + Prometheus | Workload metrics and queries | Counters/histograms in the workloads, PromQL for the safety checks. |
| httpx | Workload-to-workload calls, Prometheus client, demo script, tests | Async + sync, mock transports for tests. |
| PyYAML | Safety policy file | Human-editable thresholds. |
| Gymnasium | RL environment API | Standard env interface used by SB3. |
| Stable-Baselines3 (+ PyTorch) | PPO | Well-tested implementation; optional extra (`requirements-rl.txt`). |
| React 18 + TypeScript + Vite | Dashboard | Fast dev server with API proxy; typed components. |
| Cytoscape.js | Graph view | Interactive graph layout for the dependency graph. |
| pytest + pytest-asyncio | Tests | Fixtures, async tests, dependency overrides. |
| Docker / Kubernetes manifests | Testbed packaging | Reproducible workloads in the `crypto-testbed` namespace. |
| **cryptography** | PDF demo: RSA-OAEP, X25519, ML-KEM-768, HKDF, AES-GCM | Added at the project owner's request for the PDF demo. Audited library; provides ML-KEM so no primitive is implemented here. |
| **pypdf** | PDF demo: RC4-128 and AES-256 PDF encryption, reading `/Encrypt` | Added at the project owner's request; pure Python standard PDF security handler. |

Deliberately not used: message brokers (Redis, NATS, Kafka), Neo4j, Temporal, Terraform/Ansible, Istio, OpenTelemetry, Grafana, gRPC, matplotlib (experiment charts are hand-written SVG).
