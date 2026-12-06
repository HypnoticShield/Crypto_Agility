"""
Real post-quantum TLS lab (Docker).

Five small Alpine containers run OpenSSL 3.5, which implements ML-KEM (FIPS 203) and ML-DSA
(FIPS 204) natively, including the hybrid X25519MLKEM768 TLS 1.3 group. Four of them mirror the
testbed services (client-service -> service-a -> {service-b, service-c}); `bench` accepts every
group so key-exchange options can be timed against each other.

Each node's TLS server follows a crypto profile:

    LEGACY          TLS 1.2 only, X25519/P-256, RSA-2048 certificate
    HYBRID_CAPABLE  TLS 1.2 + 1.3, X25519MLKEM768 preferred, classical fallback, RSA-2048 certificate
    MIGRATED        TLS 1.3 only, X25519MLKEM768 / MLKEM768 only, ML-DSA-65 certificate

`verify()` copies the inventory's profiles onto the nodes and performs real handshakes along every
dependency edge, reporting the negotiated protocol, group, signature and latency. Nothing here is
simulated; if Docker is not running, every call says so and the rest of the system carries on in
simulation mode.

Latency note: handshakes are driven by `openssl s_client` inside the calling container, so each
measurement includes starting a process. That start-up cost is measured separately and subtracted.
"""

from __future__ import annotations

import asyncio
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

COMPOSE_FILE = Path(__file__).resolve().parents[2] / "testbed" / "pqc" / "docker-compose.yml"
LAB_SERVICES = ["client-service", "service-a", "service-b", "service-c"]
BENCH_GROUPS = ["X25519", "X25519MLKEM768", "MLKEM768", "SecP384r1MLKEM1024", "MLKEM1024"]
PROFILES = {"LEGACY", "HYBRID_CAPABLE", "MIGRATED"}


def container(service: str) -> str:
    return f"pqc-{service}"


def _run(args: List[str], timeout: int = 60) -> Tuple[int, str]:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, "docker CLI not found"
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s"


async def _arun(args: List[str], timeout: int = 60) -> Tuple[int, str]:
    return await asyncio.to_thread(_run, args, timeout)


def parse_probe(output: str) -> Dict[str, Any]:
    def grab(pattern: str) -> Optional[str]:
        m = re.search(pattern, output)
        return m.group(1).strip() if m else None

    base = grab(r"BASE_NS=(\d+)")
    total = grab(r"TOTAL_NS=(\d+)")
    ok = grab(r"OK=(\d+)/(\d+)")
    group = grab(r"Negotiated TLS1\.3 group:\s*(\S+)") or grab(r"Peer Temp Key:\s*([^,\n]+)")
    alert = grab(r"(tlsv1 alert [a-z ]+|handshake failure|no protocols available|unsupported protocol)")
    latency = None
    if base and total:
        latency = round(max(int(total) - int(base), 0) / 1e6, 2)
    return {
        "ok": bool(ok and int(ok) > 0),
        "protocol": grab(r"Protocol version:\s*(\S+)"),
        "group": group,
        "post_quantum_kex": bool(group and "MLKEM" in group.upper()),
        "signature": grab(r"Signature type:\s*(\S+)"),
        "ciphersuite": grab(r"Ciphersuite:\s*(\S+)"),
        "handshake_ms": latency,
        "error": None if ok and int(ok) > 0 else (alert or "handshake failed"),
    }


async def docker_available() -> Tuple[bool, str]:
    if shutil.which("docker") is None:
        return False, "Docker CLI is not installed."
    code, out = await _arun(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=15)
    if code != 0:
        return False, "Docker is installed but not running. Start Docker Desktop to use the real PQC lab."
    return True, f"Docker {out.strip()}"


async def status() -> Dict[str, Any]:
    ok, detail = await docker_available()
    if not ok:
        return {"available": False, "running": False, "detail": detail, "nodes": []}
    nodes = []
    for svc in LAB_SERVICES + ["bench"]:
        code, out = await _arun(["docker", "exec", container(svc), "cat", "/profile"], timeout=15)
        nodes.append({"service": svc, "running": code == 0, "profile": out.strip() if code == 0 else None})
    code, version = await _arun(["docker", "exec", container("bench"), "openssl", "version"], timeout=15)
    return {
        "available": True,
        "running": all(n["running"] for n in nodes),
        "detail": detail,
        "openssl": version.strip().split(" (")[0] if code == 0 else None,
        "nodes": nodes,
    }


async def start() -> Dict[str, Any]:
    ok, detail = await docker_available()
    if not ok:
        return {"started": False, "detail": detail}
    code, out = await _arun(["docker", "compose", "-f", str(COMPOSE_FILE), "up", "-d", "--build"], timeout=600)
    await asyncio.sleep(2)
    return {"started": code == 0, "detail": out[-1500:]}


async def stop() -> Dict[str, Any]:
    code, out = await _arun(["docker", "compose", "-f", str(COMPOSE_FILE), "down"], timeout=120)
    return {"stopped": code == 0, "detail": out[-800:]}


async def set_profile(service: str, profile: str) -> bool:
    if service not in LAB_SERVICES or profile not in PROFILES:
        return False
    code, _ = await _arun(
        ["docker", "exec", container(service), "sh", "-c", f"echo {profile} > /profile; kill $(cat /server.pid) 2>/dev/null; true"],
        timeout=15,
    )
    return code == 0


async def probe(src: str, tgt: str, client: str, n: int = 3) -> Dict[str, Any]:
    code, out = await _arun(["docker", "exec", container(src), "/probe.sh", tgt, client, str(n)], timeout=30 + 6 * n)
    if code != 0 and "BASE_NS" not in out:
        return {"ok": False, "error": out.strip()[-300:] or "probe failed"}
    return parse_probe(out)


async def verify(profiles: Dict[str, str], dependencies: List[Tuple[str, str]], n: int = 3) -> Dict[str, Any]:
    """Apply inventory profiles to lab nodes, then shake hands along every edge for real."""
    st = await status()
    if not st["running"]:
        return {"available": st["available"], "running": False, "detail": st["detail"], "edges": []}
    applied = {}
    for svc in LAB_SERVICES:
        if svc in profiles:
            applied[svc] = profiles[svc] if await set_profile(svc, profiles[svc]) else "error"
    await asyncio.sleep(1.0)  # let servers restart with the new profile
    edges = []
    for src, tgt in dependencies:
        if src not in LAB_SERVICES or tgt not in LAB_SERVICES:
            edges.append({"source": src, "target": tgt, "ok": None, "error": "not part of the lab"})
            continue
        result = await probe(src, tgt, profiles.get(src, "LEGACY"), n)
        edges.append({"source": src, "target": tgt, "client_profile": profiles.get(src), "server_profile": profiles.get(tgt), **result})
    return {"available": True, "running": True, "openssl": st.get("openssl"), "applied": applied, "edges": edges}


async def benchmark(n: int = 15, groups: Optional[List[str]] = None) -> Dict[str, Any]:
    st = await status()
    if not st["running"]:
        return {"available": st["available"], "running": False, "detail": st["detail"], "results": []}
    results = []
    for g in groups or BENCH_GROUPS:
        r = await probe("client-service", "bench", g, n)
        results.append({"group": g, "runs": n, **r})
    return {"available": True, "running": True, "openssl": st.get("openssl"), "results": results}
