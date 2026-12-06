"""
REST endpoints for the insight features: quantum risk, RL explainability, chaos mode,
compliance report and the real PQC lab.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from crypto_agility import pqc_lab, quantum_risk
from crypto_agility.config import settings
from crypto_agility.database import get_db
from crypto_agility.models import MigrationPlanRecord, Service
from crypto_agility.planning import get_planner, planning_state_from_db

router = APIRouter()


def _require_inventory(db: Session) -> None:
    if db.query(Service).count() == 0:
        raise HTTPException(status_code=409, detail="Inventory is empty; run discovery (Scan Testbed) first.")


# --- Quantum risk -------------------------------------------------------------------------


@router.get("/api/risk", tags=["Insights"], summary="Harvest-now-decrypt-later risk per service and readiness over time")
def get_risk(
    crqc_year: int = Query(2035, ge=2026, le=2060),
    migration_years: float = Query(2.0, ge=0, le=20),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _require_inventory(db)
    state = planning_state_from_db(db)
    assumptions = {"crqc_year": crqc_year, "migration_years": migration_years}
    result = quantum_risk.assess(state, **assumptions)
    result["unmigrated"] = quantum_risk.unmigrated(state, **assumptions)
    result["history"] = quantum_risk.history(db, state, **assumptions)
    return result


# --- RL explainability --------------------------------------------------------------------


@router.get("/api/rl/explain", tags=["Insights"], summary="Why the RL planner picks each step")
def rl_explain(db: Session = Depends(get_db)) -> Dict[str, Any]:
    _require_inventory(db)
    try:
        from crypto_agility.rl.explain import try_explain

        return try_explain(planning_state_from_db(db, "MIGRATED"))
    except (ImportError, FileNotFoundError) as exc:
        raise HTTPException(status_code=503, detail=f"RL planner unavailable: {exc}")


# --- Chaos mode ---------------------------------------------------------------------------


class ChaosRequest(BaseModel):
    planners: List[Literal["manual", "heuristic", "rl"]] = ["manual", "heuristic", "rl"]
    intensity: float = Field(0.5, ge=0.05, le=1.0)
    seed: Optional[int] = None
    from_legacy: bool = Field(True, description="Start every planner from an all-LEGACY copy of the current twin")


@router.post("/api/chaos/run", tags=["Insights"], summary="Inject random handshake failures and compare planners")
async def chaos_run(req: ChaosRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    import random

    from crypto_agility.chaos import run_chaos
    from crypto_agility.routes_migration import get_twin

    _require_inventory(db)
    if not settings.ALLOW_FAULT_INJECTION:
        raise HTTPException(status_code=403, detail="Fault injection is disabled.")
    base = copy.deepcopy(get_twin(db))
    base.recorded_overrides.clear()
    for svc in base.services.values():
        svc.hidden_faults = {}
        svc.fault = "none"
        if req.from_legacy:
            svc.profile = "LEGACY"
    base.clock = 0.0
    base.degraded_seconds = 0.0
    planners: Dict[str, Any] = {}
    notes = []
    for name in dict.fromkeys(req.planners):
        try:
            planners[name] = get_planner(name)
        except (ImportError, FileNotFoundError) as exc:
            notes.append(f"{name} planner skipped: {exc}")
    if not planners:
        raise HTTPException(status_code=503, detail="; ".join(notes) or "No planner available.")
    seed = req.seed if req.seed is not None else random.randint(1, 10_000)
    result = await run_chaos(base, planners, seed=seed, intensity=req.intensity)
    result["notes"] = notes
    result["dependencies"] = base.dependencies
    return result


# --- Compliance report --------------------------------------------------------------------


def _plans(db: Session) -> List[Dict[str, Any]]:
    plans = db.query(MigrationPlanRecord).order_by(MigrationPlanRecord.created_at.desc()).limit(10).all()
    return [
        {
            "planner": p.planner,
            "status": p.status,
            "created_at": p.created_at,
            "steps": [{"service": s.service_name, "to": s.to_profile, "status": s.status} for s in p.steps],
        }
        for p in plans
    ]


@router.get("/api/compliance/report.pdf", tags=["Insights"], summary="Compliance PDF (FIPS 203/204/205, IR 8547, CNSA 2.0)")
async def compliance_report(lab: bool = Query(True, description="Include real handshake results if the Docker lab runs"),
                            crqc_year: int = Query(2035, ge=2026, le=2060),
                            migration_years: float = Query(2.0, ge=0, le=20),
                            db: Session = Depends(get_db)):
    from crypto_agility.compliance import build_report

    _require_inventory(db)
    state = planning_state_from_db(db)
    risk = quantum_risk.assess(state, crqc_year=crqc_year, migration_years=migration_years)
    lab_result = None
    if lab:
        st = await pqc_lab.status()
        if st["running"]:
            lab_result = await pqc_lab.verify({s.name: s.crypto_profile.upper() for s in state.services}, state.dependencies, n=1)
    pdf = build_report(risk, _plans(db), lab_result)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="pqc-compliance-report.pdf"'})


# --- Real PQC lab -------------------------------------------------------------------------


@router.get("/api/pqc-lab/status", tags=["PQC lab"], summary="Is the Docker PQC lab running?")
async def lab_status() -> Dict[str, Any]:
    return await pqc_lab.status()


@router.post("/api/pqc-lab/start", tags=["PQC lab"], summary="Build and start the lab containers")
async def lab_start() -> Dict[str, Any]:
    return await pqc_lab.start()


@router.post("/api/pqc-lab/stop", tags=["PQC lab"], summary="Stop and remove the lab containers")
async def lab_stop() -> Dict[str, Any]:
    return await pqc_lab.stop()


@router.post("/api/pqc-lab/verify", tags=["PQC lab"], summary="Apply inventory profiles to the lab and handshake on every edge")
async def lab_verify(runs: int = Query(3, ge=1, le=20), db: Session = Depends(get_db)) -> Dict[str, Any]:
    _require_inventory(db)
    state = planning_state_from_db(db)
    return await pqc_lab.verify({s.name: s.crypto_profile.upper() for s in state.services}, state.dependencies, n=runs)


@router.post("/api/pqc-lab/benchmark", tags=["PQC lab"], summary="Time real handshakes per key-exchange group")
async def lab_benchmark(runs: int = Query(15, ge=1, le=50)) -> Dict[str, Any]:
    return await pqc_lab.benchmark(n=runs)
