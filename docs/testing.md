# Testing

```bash
source .venv/bin/activate
pip install -r requirements-rl.txt   # optional; RL tests are skipped without it
pytest                               # pytest.ini sets pythonpath=src and asyncio_mode=auto
```

Result at M12: **234 passed** (about 6 s).

| File | Tests | What it covers |
|---|---|---|
| `test_config.py`, `test_database.py`, `test_health.py` | 6 | Settings, DB health, `/health` |
| `test_crypto_profiles.py`, `test_workload_service.py`, `test_incompatibility_scenario.py` | 7 | Workload TLS profiles and the LEGACY↔MIGRATED failure |
| `test_discovery_inventory.py` | 4 | Discovery fallback, inventory sync |
| `test_graph.py` | 5 | Graph, cycles, impact, candidates |
| `test_m6_compatibility_engine.py` | 47 | Full compatibility matrix and migration validation |
| `test_m6_state_machine.py` | 108 | Every allowed and forbidden transition |
| `test_m7_planning.py` | 10 | Manual/heuristic planners, safety of every plan step, skipping failed services |
| `test_m8_executor_telemetry.py` | 10 | Kubernetes executor against a fake API (namespace guard, snapshot, patch, rollback, timeout); PromQL adapter with a stub transport |
| `test_m9_closed_loop.py` | 10 | Policy rules, healthy run, fault → rollback → re-plan, stale inventory, manual blocked, no telemetry → no change, executor rollback in the loop |
| `test_m9_api.py` | 4 | Planning, orchestrator and timeline endpoints |
| `test_m10_rl.py` | 9 | Env reset/step, reproducibility, penalties, masking, RL planner interface and safety |
| `test_m11_experiments.py` | 5 | Same scenarios per planner, reproducibility, outputs, API |
| `test_pdf_demo.py` | 9 | PDF cipher and envelope per profile, reader access matches matrix, blocked jump, API |

## Test doubles

- `tests/fakes.py`: `FakeAppsV1Api` records patches and simulates rollouts.
- `httpx.MockTransport` stubs Prometheus responses.
- The digital twin provides deterministic telemetry for orchestrator tests.
- `conftest.py`: in-memory SQLite with `StaticPool` and a FastAPI dependency override for `get_db`.

## Manual / integration checks done during development

- Workload TLS profiles verified with real local processes: a LEGACY client calling a MIGRATED server fails with an SSL error; HYBRID works with both; `FAULT_MODE=error` returns 503s.
- Frontend: `npm run build` passes; the Migration, Experiments and PDF tabs were exercised in a headless browser against a running API.
- `scripts/demo.py` run end to end against the API (output in `examples/demo_output.txt`).
- Not done: a live Kubernetes + Prometheus run (no cluster available in the development container).
