"""M7-M9 REST API in simulation mode (digital twin + SQLite)."""

from crypto_agility.routes_migration import reset_twin


def seed(client):
    reset_twin()
    assert client.post("/api/discovery/trigger?persist=true").status_code == 200
    assert client.post("/api/simulation/reset").status_code == 200


def test_generate_plan_endpoint(client):
    seed(client)
    res = client.post("/api/plans/generate", json={"planner": "heuristic"})
    assert res.status_code == 200
    steps = res.json()["steps"]
    assert steps[0]["service"] == "service-c" and steps[0]["to_profile"] == "HYBRID_CAPABLE"
    assert client.get("/api/planners").status_code == 200


def test_run_with_fault_rolls_back_and_recovers(client):
    seed(client)
    res = client.post(
        "/api/orchestrator/run",
        json={"planner": "heuristic", "mode": "simulation", "fault": {"service": "service-b", "mode": "latency", "on_profile": "MIGRATED"}},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["success"] and body["rollbacks"] == 1 and body["replans"] == 1

    services = {s["name"]: s for s in client.get("/api/inventory/services").json()}
    assert {s["crypto_profile"] for s in services.values()} == {"MIGRATED"}
    assert {s["migration_state"] for s in services.values()} == {"COMPLETED"}

    timeline = client.get("/api/orchestrator/timeline").json()
    assert timeline["rollbacks"][0]["service"] == "service-b" and timeline["rollbacks"][0]["verified"]
    assert "latency" in timeline["rollbacks"][0]["reason"]
    assert any(e["type"] == "REPLAN" for e in timeline["events"])
    plans = client.get("/api/orchestrator/plans").json()
    assert {p["status"] for p in plans} == {"ROLLED_BACK", "COMPLETED"}


def test_stale_inventory_demo(client):
    seed(client)
    r = client.post("/api/demo/stale-inventory", json={"service": "service-a", "recorded_profile": "HYBRID_CAPABLE"})
    assert r.json()["actual_profile"] == "LEGACY"
    body = client.post("/api/orchestrator/run", json={"planner": "heuristic", "mode": "simulation"}).json()
    assert body["rollbacks"] == 1 and body["success"]


def test_manual_run_is_blocked(client):
    seed(client)
    body = client.post("/api/orchestrator/run", json={"planner": "manual", "mode": "simulation", "max_replans": 0}).json()
    assert not body["success"] and body["compatibility_blocks"] == 1
    assert client.get("/api/telemetry/service-a?mode=simulation").json()["handshake_failures"] == 0
