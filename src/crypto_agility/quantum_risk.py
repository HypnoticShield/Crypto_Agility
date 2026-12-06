"""
Quantum risk scoring: "harvest now, decrypt later" (HNDL) exposure per service, and readiness over time.

The model is deliberately simple and every input is visible:

* **Exposure** is about confidentiality of traffic recorded today. A TLS connection is protected
  against HNDL only if it negotiates a post-quantum (hybrid ML-KEM) key exchange, which needs BOTH
  ends at HYBRID_CAPABLE or better. A service's exposure is the share of its connections (incoming
  and outgoing dependency edges) that still fall back to classical ECDHE/RSA key exchange. A service
  with no edges is judged by its own profile.
* **Shelf life** (Mosca's x) is how many years the service's data must stay secret, from criticality.
* **Migration time** (Mosca's y) and **years until a cryptographically relevant quantum computer**
  (Mosca's z, counted from the CRQC year) are assumptions the caller can change.

Mosca's inequality: data is at risk when x + y > z. The score scales exposure by how far the
inequality is exceeded, capped at 100.
"""

from __future__ import annotations

import datetime as _dt
from typing import Any, Dict, List, Optional

from sqlalchemy import JSON, Column, DateTime, Integer, String

from crypto_agility.database import Base
from crypto_agility.planning import PlanningState, rung

SHELF_LIFE_YEARS: Dict[str, float] = {"LOW": 1, "MEDIUM": 5, "HIGH": 10, "CRITICAL": 25}

PROFILE_CRYPTO: Dict[str, Dict[str, str]] = {
    "LEGACY": {
        "tls": "TLS 1.2",
        "key_exchange": "ECDHE (X25519 / P-256)",
        "signature": "RSA-2048",
        "pq_status": "Quantum-vulnerable",
    },
    "HYBRID_CAPABLE": {
        "tls": "TLS 1.2 + 1.3",
        "key_exchange": "X25519MLKEM768 offered, classical fallback for legacy peers",
        "signature": "RSA-2048",
        "pq_status": "PQ key exchange where the peer supports it",
    },
    "MIGRATED": {
        "tls": "TLS 1.3 only",
        "key_exchange": "X25519MLKEM768 (hybrid ML-KEM-768, FIPS 203)",
        "signature": "RSA-2048 in the cluster testbed; ML-DSA-65 (FIPS 204) in the PQC lab",
        "pq_status": "PQ key exchange on every connection",
    },
}


class RiskTimelinePoint(Base):
    """One point on the readiness chart. Stores the crypto profiles, so risk can be re-scored under any assumptions."""

    __tablename__ = "risk_timeline"

    id = Column(Integer, primary_key=True, autoincrement=True)
    at = Column(DateTime, default=lambda: _dt.datetime.now(_dt.timezone.utc))
    event = Column(String(20), nullable=False)  # reset | start (both begin a new chart) | step | rollback | rediscovered
    label = Column(String(120), default="")
    profiles = Column(JSON, nullable=False)


def edge_is_pq(src_profile: str, tgt_profile: str) -> bool:
    """Both ends speak TLS 1.3 with a hybrid ML-KEM group, so that group is negotiated."""
    return rung(src_profile) >= 1 and rung(tgt_profile) >= 1


def assess(
    state: PlanningState,
    crqc_year: int = 2035,
    migration_years: float = 2.0,
    now_year: Optional[int] = None,
) -> Dict[str, Any]:
    now_year = now_year or _dt.date.today().year
    years_to_crqc = max(crqc_year - now_year, 0.5)
    profiles = {s.name: s.crypto_profile.upper() for s in state.services}

    services: List[Dict[str, Any]] = []
    for s in state.services:
        edges = [(a, b) for a, b in state.dependencies if s.name in (a, b)]
        classical = [(a, b) for a, b in edges if not edge_is_pq(profiles[a], profiles[b])]
        if edges:
            exposure = len(classical) / len(edges)
        else:
            exposure = {0: 1.0, 1: 0.5, 2: 0.0}[rung(profiles[s.name])]
        shelf = SHELF_LIFE_YEARS.get(s.criticality.upper(), 5)
        mosca = shelf + migration_years
        pressure = min(1.0, mosca / years_to_crqc)
        score = round(100 * exposure * pressure, 1)
        services.append(
            {
                "service": s.name,
                "profile": profiles[s.name],
                "criticality": s.criticality.upper(),
                "shelf_life_years": shelf,
                "exposure": round(exposure, 2),
                "classical_connections": [f"{a} -> {b}" for a, b in classical],
                "pq_connections": len(edges) - len(classical),
                "mosca_at_risk": exposure > 0 and mosca > years_to_crqc,
                "risk_score": score,
                "level": "critical" if score >= 70 else "high" if score >= 40 else "medium" if score >= 15 else "low",
                **PROFILE_CRYPTO[profiles[s.name]],
            }
        )
    services.sort(key=lambda r: -r["risk_score"])

    n = max(len(state.services), 1)
    readiness = round(100 * sum(rung(p) for p in profiles.values()) / (2 * n), 1)
    pq_edges = sum(1 for a, b in state.dependencies if edge_is_pq(profiles[a], profiles[b]))
    pq_share = round(100 * pq_edges / len(state.dependencies), 1) if state.dependencies else readiness
    return {
        "assumptions": {
            "crqc_year": crqc_year,
            "years_to_crqc": years_to_crqc,
            "migration_years": migration_years,
            "shelf_life_years": SHELF_LIFE_YEARS,
            "model": "Mosca: at risk when shelf life + migration time > years until a CRQC; "
            "exposure = share of a service's connections still using classical key exchange.",
        },
        "readiness": readiness,
        "pq_edge_share": pq_share,
        "pq_edges": pq_edges,
        "total_edges": len(state.dependencies),
        "mean_risk": round(sum(r["risk_score"] for r in services) / n, 1),
        "at_risk_services": sum(1 for r in services if r["mosca_at_risk"]),
        "services": services,
    }


def with_profiles(state: PlanningState, profiles: Dict[str, str]) -> PlanningState:
    services = [s.model_copy(update={"crypto_profile": profiles[s.name]}) for s in state.services]
    return state.model_copy(update={"services": services})


def unmigrated(state: PlanningState, **assumptions) -> Dict[str, Any]:
    """The same system with every service still LEGACY: what the risk would be without the migration."""
    base = assess(with_profiles(state, {s.name: "LEGACY" for s in state.services}), **assumptions)
    return {
        "mean_risk": base["mean_risk"],
        "at_risk_services": base["at_risk_services"],
        "scores": {r["service"]: r["risk_score"] for r in base["services"]},
    }


def current_profiles(db) -> Dict[str, str]:
    from crypto_agility.planning import planning_state_from_db

    return {s.name: s.crypto_profile.upper() for s in planning_state_from_db(db).services}


def _last_point(db) -> Optional[RiskTimelinePoint]:
    return db.query(RiskTimelinePoint).order_by(RiskTimelinePoint.id.desc()).first()


def record_reset(db) -> None:
    """Start a new chart. Never raises."""
    try:
        db.add(RiskTimelinePoint(event="reset", label="Start", profiles=current_profiles(db)))
        db.commit()
    except Exception:  # pragma: no cover - the chart must never break a migration
        db.rollback()


def record_run(db, start: Dict[str, str], loop) -> None:
    """Store one point per step of a migration run. Never raises."""
    try:
        steps = [s for run in loop.runs for s in run.steps if s.status in {"COMPLETED", "ROLLED_BACK"}]
        end = current_profiles(db)
        if not steps and end == start:
            return
        last = _last_point(db)
        if last is None or last.profiles != start:
            db.add(RiskTimelinePoint(event="start", label="Start", profiles=start))
        cur = dict(start)
        for s in steps:
            if s.status == "COMPLETED":
                cur = {**cur, s.service: s.to_profile.upper()}
                db.add(RiskTimelinePoint(event="step", label=f"{s.service} to {s.to_profile.upper()}", profiles=cur))
            else:
                db.add(RiskTimelinePoint(event="rollback", label=f"{s.service} rolled back", profiles=cur))
            db.flush()  # keep ids in step order
        if end != cur:
            db.add(RiskTimelinePoint(event="rediscovered", label="Rediscovered", profiles=end))
        db.commit()
    except Exception:  # pragma: no cover
        db.rollback()


def history(db, state: PlanningState, limit: int = 60, **assumptions) -> List[Dict[str, Any]]:
    """Points since the last reset, scored with the given assumptions; always ends at the current state."""
    now = {s.name: s.crypto_profile.upper() for s in state.services}
    rows = db.query(RiskTimelinePoint).order_by(RiskTimelinePoint.id.desc()).limit(limit).all()
    chart: List[RiskTimelinePoint] = []
    if rows and rows[0].profiles == now:
        for r in rows:
            if set(r.profiles) != set(now):
                break
            chart.append(r)
            if r.event in {"reset", "start"}:
                break
        chart.reverse()
    if not chart:  # nothing recorded, or the inventory changed outside a migration
        chart = [RiskTimelinePoint(at=_dt.datetime.now(_dt.timezone.utc), event="start", label="Now", profiles=now)]
    out = []
    for r in chart:
        a = assess(with_profiles(state, r.profiles), **assumptions)
        at = r.at if r.at.tzinfo else r.at.replace(tzinfo=_dt.timezone.utc)
        out.append({"at": at.isoformat(), "event": r.event, "label": r.label, "readiness": a["readiness"],
                    "pq_edge_share": a["pq_edge_share"], "mean_risk": a["mean_risk"]})
    return out
