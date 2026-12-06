"""Quantum risk, chaos mode, RL explainability, compliance PDF and PQC lab parsing."""

import importlib.util

import pytest

from crypto_agility import pqc_lab
from crypto_agility.planning import PlanningState, ServiceNode
from crypto_agility.quantum_risk import assess, edge_is_pq
from crypto_agility.routes_migration import reset_twin


def seed(client):
    reset_twin()
    assert client.post("/api/discovery/trigger?persist=true").status_code == 200
    assert client.post("/api/simulation/reset").status_code == 200


def _state(profiles, deps, crit="HIGH"):
    return PlanningState(
        services=[ServiceNode(name=n, crypto_profile=p, criticality=crit) for n, p in profiles.items()],
        dependencies=deps,
    )


def test_edge_needs_both_ends_hybrid_or_better():
    assert not edge_is_pq("LEGACY", "MIGRATED")
    assert not edge_is_pq("HYBRID_CAPABLE", "LEGACY")
    assert edge_is_pq("HYBRID_CAPABLE", "MIGRATED")


def test_risk_falls_as_services_migrate():
    deps = [("a", "b"), ("b", "c")]
    legacy = assess(_state({"a": "LEGACY", "b": "LEGACY", "c": "LEGACY"}, deps), now_year=2026)
    partial = assess(_state({"a": "LEGACY", "b": "HYBRID_CAPABLE", "c": "MIGRATED"}, deps), now_year=2026)
    done = assess(_state({"a": "MIGRATED", "b": "MIGRATED", "c": "MIGRATED"}, deps), now_year=2026)
    assert legacy["readiness"] == 0 and done["readiness"] == 100
    assert legacy["mean_risk"] > partial["mean_risk"] > done["mean_risk"] == 0
    b = next(s for s in partial["services"] if s["service"] == "b")
    assert b["exposure"] == 0.5 and b["classical_connections"] == ["a -> b"]
    assert legacy["at_risk_services"] == 3 and done["at_risk_services"] == 0


def test_low_criticality_far_crqc_is_not_at_risk():
    r = assess(_state({"a": "LEGACY"}, [], crit="LOW"), crqc_year=2050, now_year=2026)
    assert not r["services"][0]["mosca_at_risk"]


def test_risk_endpoint_records_history(client):
    seed(client)
    body = client.get("/api/risk").json()
    assert body["readiness"] == 0 and len(body["services"]) == 4
    assert client.post("/api/orchestrator/run", json={"planner": "heuristic", "mode": "simulation"}).status_code == 200
    body = client.get("/api/risk").json()
    assert body["readiness"] == 100 and body["mean_risk"] == 0
    readiness = [h["readiness"] for h in body["history"]]
    assert readiness == [0, 12.5, 25, 37.5, 50, 62.5, 75, 87.5, 100]
    risk = [h["mean_risk"] for h in body["history"]]
    assert risk[0] > risk[-1] == 0 and risk == sorted(risk, reverse=True)

    # running again with nothing left to do adds no points, and rescanning keeps the result
    client.post("/api/orchestrator/run", json={"planner": "heuristic", "mode": "simulation"})
    client.post("/api/discovery/trigger?persist=true")
    again = client.get("/api/risk").json()
    assert again["readiness"] == 100 and len(again["history"]) == 9

    # a reset starts a fresh chart
    client.post("/api/simulation/reset")
    assert [h["readiness"] for h in client.get("/api/risk").json()["history"]] == [0]


def test_risk_assumptions_apply_everywhere(client):
    seed(client)
    client.post("/api/orchestrator/run", json={"planner": "heuristic", "mode": "simulation"})
    late = client.get("/api/risk?crqc_year=2060&migration_years=0").json()
    soon = client.get("/api/risk?crqc_year=2029&migration_years=5").json()
    assert late["mean_risk"] == soon["mean_risk"] == 0
    assert soon["unmigrated"]["mean_risk"] > late["unmigrated"]["mean_risk"] > 0
    assert soon["unmigrated"]["at_risk_services"] > late["unmigrated"]["at_risk_services"]
    assert soon["history"][0]["mean_risk"] == soon["unmigrated"]["mean_risk"]
    assert client.get("/api/compliance/report.pdf?lab=false&crqc_year=2029&migration_years=5").status_code == 200


def test_chaos_compares_planners_without_touching_inventory(client):
    seed(client)
    body = client.post("/api/chaos/run", json={"planners": ["manual", "heuristic"], "seed": 7, "intensity": 0.8}).json()
    assert body["faults"]
    by = {r["planner"]: r for r in body["results"]}
    assert by["heuristic"]["success"] and not by["manual"]["success"]
    assert set(by["heuristic"]["start_profiles"].values()) == {"LEGACY"}
    services = client.get("/api/inventory/services").json()
    assert {s["crypto_profile"] for s in services} == {"LEGACY"}


def test_compliance_pdf(client):
    seed(client)
    res = client.get("/api/compliance/report.pdf?lab=false")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.content.startswith(b"%PDF")


@pytest.mark.skipif(importlib.util.find_spec("stable_baselines3") is None, reason="RL extras not installed")
def test_rl_explain(client):
    seed(client)
    body = client.get("/api/rl/explain").json()
    assert body["decisions"], body
    first = body["decisions"][0]
    assert abs(sum(c["masked_probability"] for c in first["candidates"]) - 1) < 1e-3
    assert all(c["masked_probability"] == 0 for c in first["candidates"] if not c["allowed"])
    assert body["topological"]["sequence"] and body["heuristic"]["sequence"]


def test_parse_probe_output():
    out = """BASE_NS=3000000
TOTAL_NS=21000000
OK=3/3
CONNECTION ESTABLISHED
Protocol version: TLSv1.3
Ciphersuite: TLS_AES_256_GCM_SHA384
Signature type: mldsa65
Negotiated TLS1.3 group: X25519MLKEM768
"""
    r = pqc_lab.parse_probe(out)
    assert r["ok"] and r["post_quantum_kex"] and r["group"] == "X25519MLKEM768"
    assert r["signature"] == "mldsa65" and r["handshake_ms"] == 18.0

    failed = pqc_lab.parse_probe("BASE_NS=1\nTOTAL_NS=2\nOK=0/1\nerror:...:tlsv1 alert protocol version:...")
    assert not failed["ok"] and "protocol version" in failed["error"]

    classical = pqc_lab.parse_probe("BASE_NS=1\nTOTAL_NS=2\nOK=1/1\nPeer Temp Key: X25519, 253 bits\n")
    assert classical["group"] == "X25519" and not classical["post_quantum_kex"]
