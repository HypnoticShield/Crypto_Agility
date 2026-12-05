# Database

PostgreSQL 16 in Docker (`docker-compose.yml`), SQLite in tests. Tables are created at startup with `Base.metadata.create_all` (`main.py` lifespan). ORM: SQLAlchemy 2.

| Table | Model | Written by | Key columns |
|---|---|---|---|
| `environments` | `Environment` | inventory | name, cluster type, namespace |
| `services` | `Service` | inventory, state machine, orchestrator | name, crypto_profile, migration_state, criticality, labels |
| `service_endpoints` | `ServiceEndpoint` | inventory | host, port, protocol, tls_enabled |
| `crypto_observations` | `CryptoObservation` | discovery probe | negotiated TLS version, cipher, timestamp |
| `dependencies` | `Dependency` | inventory | source_service_id → target_service_id, protocol |
| `state_transition_history` | `StateTransitionHistory` | state machine, orchestrator | service, from_state, to_state, reason, timestamp |
| `migration_plans` | `MigrationPlanRecord` | orchestrator | planner, target_profile, status, summary, created/finished |
| `migration_steps` | `MigrationStepRecord` | orchestrator | plan_id, order, service, from/to profile, status, reason, result |
| `telemetry_snapshots` | `TelemetrySnapshot` | orchestrator | plan_id, step, service, kind (baseline/observation/recovery), verdict, metrics JSON |
| `rollback_events` | `RollbackEvent` | orchestrator | plan_id, service, reason, snapshot JSON, verified |
| `execution_events` | `ExecutionEvent` | orchestrator | plan_id, service, event_type, message, details, seq |
| `experiments` | `Experiment` | experiments API | name, config JSON, summary JSON |

Relationships: a service has endpoints, observations and outgoing/incoming dependencies; a plan has steps. Rollback counts per service (used by planners to avoid repeatedly failing services) are computed from `rollback_events`.

No secrets or private keys are stored. The PDF demo keeps its throwaway keys in memory only.
