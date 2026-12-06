# Insight features

Six features layered on the orchestrator. All of them work in simulation mode; the PQC lab adds real handshakes when Docker is running.

## 1. Real PQC TLS lab (`testbed/pqc/`, `src/crypto_agility/pqc_lab.py`)

Five Alpine 3.22 containers with OpenSSL 3.5 (native ML-KEM and ML-DSA, no oqs-provider needed). Each runs `openssl s_server` whose settings follow `/profile`:

| Profile | Protocol | Key-exchange groups | Certificate |
|---|---|---|---|
| LEGACY | TLS 1.2 only | X25519, P-256 | RSA-2048 |
| HYBRID_CAPABLE | TLS 1.2 + 1.3 | X25519MLKEM768 preferred, X25519, P-256 | RSA-2048 |
| MIGRATED | TLS 1.3 only | X25519MLKEM768, MLKEM768 | ML-DSA-65 |
| BENCH (`bench` node) | TLS 1.3 | every group | RSA-2048 |

`POST /api/pqc-lab/verify` writes the inventory's profiles to the nodes, restarts their servers and runs `probe.sh` from each caller to each callee, so a LEGACY client really fails against a MIGRATED server (`tlsv1 alert protocol version`). `POST /api/pqc-lab/benchmark` times 15 handshakes per group. Latency subtracts the measured cost of starting `openssl`, so compare groups with each other rather than reading absolute numbers.

Endpoints: `GET /api/pqc-lab/status`, `POST /api/pqc-lab/start`, `POST /api/pqc-lab/stop`, `POST /api/pqc-lab/verify?runs=3`, `POST /api/pqc-lab/benchmark?runs=15`.

## 2. Live migration replay (`frontend/src/replay.tsx`)

After **Run closed loop**, the run is turned into frames: one per completed step; a canary frame plus a rollback frame (red flash) for rolled-back steps; an amber flash for blocked steps. Edges turn solid green when both ends are HYBRID_CAPABLE or better (both can negotiate ML-KEM). There's a scrubber, play/pause and four speeds. Chaos mode reuses the same component.

## 3. Chaos mode (`src/crypto_agility/chaos.py`, `POST /api/chaos/run`)

A seeded chaos plan gives services one-shot faults on their next rollout to a profile (handshake failures or latency spikes), plus random failures scaled by each service's risk. Every selected planner gets an identical deep copy of the twin (from all-LEGACY by default) and runs through the real orchestrator with up to 10 re-plans. The live inventory is never touched. The static runbook typically stays blocked, while the heuristic and RL planners roll back, re-plan and finish.

## 4. RL explainability (`src/crypto_agility/rl/explain.py`, `GET /api/rl/explain`)

For each decision: the PPO policy's raw probabilities over all services, the Compatibility Engine mask, the probabilities renormalised over allowed moves, the share of probability the policy put on unsafe moves, the critic's value estimate V(s), and the environment reward. The same inventory is replayed with a reverse-topological-sort baseline and with the heuristic planner, and the totals and order agreement are compared.

## 5. Quantum risk dashboard (`src/crypto_agility/quantum_risk.py`, `GET /api/risk`)

- **Exposure** = share of a service's connections still using classical key exchange (an edge is post-quantum only if both ends are HYBRID_CAPABLE or better).
- **Shelf life x** from criticality: LOW 1, MEDIUM 5, HIGH 10, CRITICAL 25 years.
- **Mosca**: at risk when x + migration time y > years until a CRQC z. y and the CRQC year are query parameters (defaults 2 years, 2035).
- **Score** = 100 × exposure × min(1, (x + y) / z).
- **Readiness** = mean profile rung (0, 50 or 100%). The chart shows one point per migration step since the last reset (`risk_timeline` table). Points store crypto profiles, so they are re-scored when the assumptions change. The report also includes the risk the same system would have without migration.

## 6. Compliance report (`src/crypto_agility/compliance.py`, `GET /api/compliance/report.pdf`)

A ReportLab PDF with a summary, a standards mapping (FIPS 203 ML-KEM, FIPS 204 ML-DSA, FIPS 205 SLH-DSA, NIST IR 8547 final, CNSA 2.0), CNSA 2.0 per-category deadlines, a per-service table, real lab handshakes (if the lab runs) and the migration history. It states the gaps plainly: cluster certificates are still RSA, SLH-DSA is unused, and ML-KEM-768 / ML-DSA-65 meet NIST but not CNSA 2.0's ML-KEM-1024 / ML-DSA-87 requirement.
