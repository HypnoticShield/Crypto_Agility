"""
Deterministic end-to-end demo against a running API (M12 demo flow).

    # terminal 1
    PYTHONPATH=src uvicorn crypto_agility.main:app --port 8000
    # terminal 2
    python scripts/demo.py            # add --pause to wait for Enter between steps

Flow: services -> discovery -> inventory -> graph -> plan -> compatibility decision -> execute
-> telemetry -> unsafe/incompatible change + injected fault -> detection -> rollback -> recovery
-> timeline -> planner comparison -> PDF encryption migration.
Runs in simulation mode (digital twin) unless the API was started with EXECUTION_MODE=kubernetes.
"""

from __future__ import annotations

import argparse
import json
import sys

import httpx


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--pause", action="store_true", help="wait for Enter between steps")
    args = p.parse_args()
    c = httpx.Client(base_url=args.api, timeout=120)
    step_no = 0

    def step(title: str) -> None:
        nonlocal step_no
        step_no += 1
        if args.pause and step_no > 1:
            input("\n[Enter] for next step ")
        print(f"\n=== {step_no}. {title} " + "=" * max(0, 60 - len(title)))

    def call(method: str, path: str, **kw):
        r = c.request(method, path, **kw)
        if r.status_code >= 400:
            print(f"  {method} {path} -> {r.status_code}: {r.text}")
            sys.exit(1)
        return r.json()

    step("Start environment: API health")
    h = call("GET", "/health")
    print(f"  status={h.get('status')} database={h.get('database', h.get('database_connected'))}")

    step("Run discovery (crypto-testbed namespace, or the built-in testbed fallback)")
    d = call("POST", "/api/discovery/trigger", params={"namespace": "crypto-testbed", "persist": True})
    print(f"  discovered {d['discovered_count']} services in {d['environment']}")

    step("Reset simulation to the all-LEGACY start (deterministic)")
    call("POST", "/api/simulation/reset")

    step("Show inventory")
    services = call("GET", "/api/inventory/services")
    for s in services:
        print(f"  {s['name']:<16} {s['crypto_profile']:<15} {s['migration_state']:<11} criticality={s['criticality']}")
    ids = {s["name"]: s["id"] for s in services}

    step("Show dependency graph")
    g = call("GET", "/api/graph")
    names = {n["data"]["id"]: n["data"]["name"] for n in g["elements"]["nodes"]}
    for e in g["elements"]["edges"]:
        print(f"  {names[e['data']['source']]} -> {names[e['data']['target']]}  (A -> B means A calls B)")
    print(f"  DAG={g['is_dag']}  leaf-first candidates={g['migration_candidates']}")

    step("Generate a migration plan (heuristic planner)")
    plan = call("POST", "/api/plans/generate", json={"planner": "heuristic", "target_profile": "MIGRATED"})
    for st in plan["steps"]:
        print(f"  {st['order']:>2}. {st['service']:<15} {st['from_profile']} -> {st['to_profile']}")

    step("Show a compatibility decision: jump service-b LEGACY -> MIGRATED")
    v = call("POST", f"/api/compatibility/validate-service/{ids['service-b']}", json={"proposed_capability": "MIGRATED"})
    print(f"  safe={v['is_safe']}")
    for b in v.get("blockers", []):
        print(f"  blocker: {b}")

    step("Execute: closed loop with a fault injected on service-b at MIGRATED")
    loop = call("POST", "/api/orchestrator/run", json={
        "planner": "heuristic", "target_profile": "MIGRATED", "max_replans": 2,
        "fault": {"service": "service-b", "mode": "error", "on_profile": "MIGRATED"},
    })
    for i, run in enumerate(loop["runs"], 1):
        print(f"  run {i}: {run['status']}")
        for st in run["steps"]:
            print(f"     {st['service']:<15} {st['from_profile']:>14} -> {st['to_profile']:<15} {st['status']:<12} {st['detail']}")
    print(f"  success={loop['success']} rollbacks={loop['rollbacks']} replans={loop['replans']}: {loop['message']}")

    step("Show telemetry captured around the failed step (baseline vs observed)")
    tl = call("GET", "/api/orchestrator/timeline", params={"limit": 2000})
    failed_plan = loop["runs"][0]["plan_id"]
    for t in [t for t in tl["telemetry"] if t["service"] == "service-b" and t["plan_id"] == failed_plan][-3:]:
        m = t["metrics"]
        print(f"  {t['kind']:<9} verdict={t['verdict'] or '-':<10} requests={m['requests']:.0f} "
              f"failures={m['failures']:.0f} handshake_failures={m['handshake_failures']:.0f} p95={m['p95_latency_ms']}ms")

    step("Detect failure -> rollback -> verify recovery")
    for rb in tl["rollbacks"][-3:]:
        print(f"  rollback of {rb['service']}: verified={rb['verified']}  reason: {rb['reason']}")

    step("Stale inventory: inventory wrongly says service-a is already HYBRID")
    call("POST", "/api/simulation/reset")
    call("POST", "/api/demo/stale-inventory", json={"service": "service-a", "recorded_profile": "HYBRID_CAPABLE"})
    loop2 = call("POST", "/api/orchestrator/run", json={"planner": "heuristic", "target_profile": "MIGRATED"})
    print(f"  first run: {loop2['runs'][0]['status']}: {loop2['runs'][0]['message']}")
    print(f"  after rediscovery + re-plan: success={loop2['success']} ({loop2['message']})")

    step("Show the timeline (last events)")
    tl = call("GET", "/api/orchestrator/timeline", params={"limit": 2000})
    for e in tl["events"][-12:]:
        print(f"  {e['type']:<13} {e['service'] or '':<15} {e['message'][:90]}")

    step("Planner comparison (10 generated scenarios)")
    exp = call("POST", "/api/experiments/run", json={"scenarios": 10})
    print(f"  {'planner':<10} {'success':>8} {'compat':>7} {'rollbk':>7} {'downtime':>9}")
    for name, s in exp["summary"].items():
        print(f"  {name:<10} {s['success_rate']:>8.0%} {s['mean_compatibility_failures']:>7} {s['mean_rollbacks']:>7} "
              f"{s['mean_downtime_service_seconds']:>9}")
    for n in exp["notes"]:
        print(f"  note: {n}")

    step("PDF demo: change a document's encryption legacy -> hybrid -> post-quantum")
    pdf = call("POST", "/api/pdf-demo/run", json={})
    for st in pdf["stages"]:
        opened = ", ".join(f"{r['reader']}({r['reader_profile']})={'open' if r['opened'] else 'LOCKED'}" for r in st["readers"])
        print(f"  {st['profile']:<15} PDF {st['pdf_encryption']['cipher']:<16} key wrap {' + '.join(st['envelope_methods'])}")
        print(f"  {'':<15} {opened}")
    print(f"  direct LEGACY -> MIGRATED allowed? {pdf['blocked_jump']['allowed']}")
    print(f"  download files from {args.api}/api/pdf-demo/files/<name>: {', '.join(pdf['downloads'])}")

    print("\nDemo complete.")
    c.close()


if __name__ == "__main__":
    main()
