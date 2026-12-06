"""
REST endpoints for planning (M7), telemetry (M8) and closed-loop orchestration (M9).

Route handlers stay thin: they build the right adapters for the configured execution mode
and delegate all workflow logic to the Orchestrator.
"""

from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from crypto_agility.config import settings
from crypto_agility.database import get_db
from crypto_agility.models import (
    ExecutionEvent,
    MigrationPlanRecord,
    RollbackEvent,
    Service,
    TelemetrySnapshot,
)
from crypto_agility.orchestrator import DatabaseRecorder, FaultInjection, LoopResult, Orchestrator
from crypto_agility.planning import MigrationPlan, get_planner, planning_state_from_db
from crypto_agility.policy import SafetyPolicy
from crypto_agility.simulation import DigitalTwin, DigitalTwinExecutor, DigitalTwinTelemetry
from crypto_agility.telemetry import TelemetrySample

router = APIRouter()

Mode = Literal["kubernetes", "simulation"]

# The digital twin is the "real world" in simulation mode, so it must outlive a single request.
_twin: Optional[DigitalTwin] = None


def get_twin(db: Session) -> DigitalTwin:
    global _twin
    if _twin is None or set(_twin.services) != {s.name for s in db.query(Service).all()}:
        _twin = DigitalTwin.from_planning_state(planning_state_from_db(db))
    return _twin


def reset_twin() -> None:
    global _twin
    _twin = None


def refresh_from_twin(db: Session) -> None:
    """After a simulated rescan, record what the running twin (if any) actually uses."""
    if _twin is not None:
        build_adapters("simulation", db)[2]()


def build_adapters(mode: str, db: Session):
    """Returns (executor, telemetry, refresh_inventory) for the execution mode."""
    if mode == "kubernetes":
        from crypto_agility.discovery import discovery_engine
        from crypto_agility.executor import KubernetesExecutor
        from crypto_agility.inventory import inventory_service
        from crypto_agility.telemetry import PrometheusTelemetry

        def refresh():
            report = discovery_engine.discover_all(namespace=settings.TESTBED_NAMESPACE)
            inventory_service.sync_discovery_report(db, report)

        return KubernetesExecutor(), PrometheusTelemetry(), refresh

    twin = get_twin(db)

    def refresh_twin():
        twin.rediscover()
        for name, svc in twin.services.items():
            row = db.query(Service).filter(Service.name == name).first()
            if row is not None:
                row.crypto_profile = svc.profile
        db.commit()

    return DigitalTwinExecutor(twin), DigitalTwinTelemetry(twin), refresh_twin


# --- M7: planning ---------------------------------------------------------------------


class PlanRequest(BaseModel):
    planner: Literal["manual", "heuristic", "rl"] = "heuristic"
    target_profile: Literal["HYBRID_CAPABLE", "MIGRATED"] = "MIGRATED"


@router.get("/api/planners", tags=["Planning"], summary="List available planners")
def list_planners() -> List[Dict[str, str]]:
    return [
        {"name": "manual", "description": "Static runbook baseline (alphabetical, straight to target)."},
        {"name": "heuristic", "description": "Deterministic dependency- and compatibility-aware planner."},
        {"name": "rl", "description": "PPO policy trained on the digital twin (needs the RL extras and a trained model)."},
    ]


@router.post("/api/plans/generate", response_model=MigrationPlan, tags=["Planning"], summary="Generate a migration plan")
def generate_plan(req: PlanRequest, db: Session = Depends(get_db)) -> MigrationPlan:
    if db.query(Service).count() == 0:
        raise HTTPException(status_code=409, detail="Inventory is empty; run discovery first.")
    try:
        planner = get_planner(req.planner)
    except (ImportError, FileNotFoundError) as exc:
        raise HTTPException(status_code=503, detail=f"Planner '{req.planner}' unavailable: {exc}")
    return planner.generate_plan(planning_state_from_db(db, req.target_profile))


# --- M8: telemetry ----------------------------------------------------------------------


@router.get("/api/telemetry/{service_name}", tags=["Telemetry"], summary="Current telemetry for a service")
async def get_telemetry(
    service_name: str,
    window: int = Query(30, ge=5, le=3600),
    mode: Optional[Mode] = None,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    _, telemetry, _ = build_adapters(mode or settings.EXECUTION_MODE, db)
    if not await telemetry.available():
        raise HTTPException(status_code=503, detail="Telemetry source is not reachable.")
    sample: TelemetrySample = await telemetry.capture(service_name, window)
    return sample.as_dict()


# --- M9: closed loop ---------------------------------------------------------------------


class RunRequest(PlanRequest):
    max_replans: int = Field(2, ge=0, le=5)
    fault: Optional[FaultInjection] = Field(None, description="Test-only fault injection for the demo")
    mode: Optional[Mode] = None


@router.post("/api/orchestrator/run", response_model=LoopResult, tags=["Orchestration"], summary="Run the closed migration loop")
async def run_orchestrator(req: RunRequest, db: Session = Depends(get_db)) -> LoopResult:
    if db.query(Service).count() == 0:
        raise HTTPException(status_code=409, detail="Inventory is empty; run discovery first.")
    if req.fault and not settings.ALLOW_FAULT_INJECTION:
        raise HTTPException(status_code=403, detail="Fault injection is disabled.")
    try:
        planner = get_planner(req.planner)
    except (ImportError, FileNotFoundError) as exc:
        raise HTTPException(status_code=503, detail=f"Planner '{req.planner}' unavailable: {exc}")
    mode = req.mode or settings.EXECUTION_MODE
    executor, telemetry, refresh = build_adapters(mode, db)
    orch = Orchestrator(executor, telemetry, recorder=DatabaseRecorder(db), policy=SafetyPolicy.load(), fault=req.fault)
    for svc in db.query(Service).all():
        orch.states[svc.name] = svc.migration_state

    def get_state(_states):
        return planning_state_from_db(db, req.target_profile)

    from crypto_agility.quantum_risk import current_profiles, record_run

    start = current_profiles(db)
    result = await orch.run_closed_loop(planner, get_state, refresh_inventory=refresh, max_replans=req.max_replans)
    record_run(db, start, result)
    return result


@router.get("/api/orchestrator/plans", tags=["Orchestration"], summary="List executed plans")
def list_plans(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    plans = db.query(MigrationPlanRecord).order_by(MigrationPlanRecord.created_at.desc()).limit(50).all()
    return [
        {
            "id": p.id,
            "planner": p.planner,
            "target_profile": p.target_profile,
            "status": p.status,
            "created_at": p.created_at,
            "finished_at": p.finished_at,
            "summary": p.summary,
            "steps": [
                {"order": s.order, "service": s.service_name, "from": s.from_profile, "to": s.to_profile, "status": s.status, "reason": s.reason, "result": s.result}
                for s in p.steps
            ],
        }
        for p in plans
    ]


@router.get("/api/orchestrator/timeline", tags=["Orchestration"], summary="Migration timeline (events in order)")
def get_timeline(plan_id: Optional[str] = None, limit: int = Query(300, le=2000), db: Session = Depends(get_db)) -> Dict[str, Any]:
    q = db.query(ExecutionEvent)
    if plan_id:
        q = q.filter(ExecutionEvent.plan_id == plan_id)
    events = q.order_by(ExecutionEvent.created_at, ExecutionEvent.seq).limit(limit).all()
    tq = db.query(TelemetrySnapshot)
    rq = db.query(RollbackEvent)
    if plan_id:
        tq = tq.filter(TelemetrySnapshot.plan_id == plan_id)
        rq = rq.filter(RollbackEvent.plan_id == plan_id)
    return {
        "events": [
            {"plan_id": e.plan_id, "service": e.service_name, "type": e.event_type, "message": e.message, "details": e.details, "at": e.created_at}
            for e in events
        ],
        "telemetry": [
            {"plan_id": t.plan_id, "step": t.step_order, "service": t.service_name, "kind": t.kind, "verdict": t.verdict, "metrics": t.metrics}
            for t in tq.order_by(TelemetrySnapshot.captured_at).all()
        ],
        "rollbacks": [
            {"plan_id": r.plan_id, "service": r.service_name, "reason": r.reason, "verified": r.verified, "at": r.created_at}
            for r in rq.order_by(RollbackEvent.created_at).all()
        ],
    }


# --- demo helpers (simulation reset, stale inventory) ------------------------------------------


@router.post("/api/simulation/reset", tags=["Demo"], summary="Reset inventory and digital twin to the all-LEGACY start")
def reset_simulation(db: Session = Depends(get_db)) -> Dict[str, Any]:
    for svc in db.query(Service).all():
        svc.crypto_profile = "LEGACY"
        svc.migration_state = "DISCOVERED"
    db.commit()
    reset_twin()
    get_twin(db)
    from crypto_agility.quantum_risk import record_reset

    record_reset(db)
    return {"status": "reset", "services": [s.name for s in db.query(Service).all()]}


class StaleInventoryRequest(BaseModel):
    service: str
    recorded_profile: Literal["LEGACY", "HYBRID_CAPABLE", "MIGRATED"]


@router.post("/api/demo/stale-inventory", tags=["Demo"], summary="Make the inventory wrong about one service (demo)")
def make_inventory_stale(req: StaleInventoryRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    """Changes only what the inventory RECORDS, not the running service. Rules will trust it; telemetry will not."""
    if not settings.ALLOW_FAULT_INJECTION:
        raise HTTPException(status_code=403, detail="Fault injection is disabled.")
    svc = db.query(Service).filter(Service.name == req.service).first()
    if not svc:
        raise HTTPException(status_code=404, detail=f"Service '{req.service}' not found.")
    if settings.EXECUTION_MODE == "simulation":
        twin = get_twin(db)
        twin.recorded_overrides[req.service] = req.recorded_profile
    actual = svc.crypto_profile
    svc.crypto_profile = req.recorded_profile
    db.commit()
    return {"service": req.service, "recorded_profile": req.recorded_profile, "actual_profile": actual}


# --- M11: experiments -------------------------------------------------------------------------


class ExperimentRequest(BaseModel):
    name: str = "planner-comparison"
    seed_start: int = Field(1000, ge=0)
    scenarios: int = Field(10, ge=1, le=50)
    planners: List[Literal["manual", "heuristic", "rl"]] = ["manual", "heuristic", "rl"]
    max_replans: int = Field(3, ge=0, le=5)


@router.post("/api/experiments/run", tags=["Experiments"], summary="Compare planners on generated digital-twin scenarios")
async def run_experiment_endpoint(req: ExperimentRequest, db: Session = Depends(get_db)) -> Dict[str, Any]:
    from crypto_agility.experiments import run_experiment, summarise
    from crypto_agility.models import Experiment

    planners = list(dict.fromkeys(req.planners))
    notes = []
    if "rl" in planners:
        try:
            get_planner("rl")
        except (ImportError, FileNotFoundError) as exc:
            planners.remove("rl")
            notes.append(f"RL planner skipped: {exc}")
    if not planners:
        raise HTTPException(status_code=503, detail="; ".join(notes) or "No planner available.")
    seeds = list(range(req.seed_start, req.seed_start + req.scenarios))
    rows = await run_experiment(seeds, planners, policy=SafetyPolicy.load(), max_replans=req.max_replans)
    summary = summarise(rows)
    config = {"seeds": f"{seeds[0]}-{seeds[-1]}", "scenario_count": len(seeds), "planners": planners, "max_replans": req.max_replans}
    record = Experiment(name=req.name, config=config, summary=summary)
    db.add(record)
    db.commit()
    return {"id": record.id, "config": config, "summary": summary, "rows": rows, "notes": notes}


@router.get("/api/experiments", tags=["Experiments"], summary="List past experiment runs")
def list_experiments(db: Session = Depends(get_db)) -> List[Dict[str, Any]]:
    from crypto_agility.models import Experiment

    rows = db.query(Experiment).order_by(Experiment.created_at.desc()).limit(20).all()
    return [{"id": e.id, "name": e.name, "config": e.config, "summary": e.summary, "created_at": e.created_at} for e in rows]


# --- PDF crypto-migration demo ----------------------------------------------------------------


class PdfDemoRequest(BaseModel):
    pdf_base64: Optional[str] = Field(None, description="Optional PDF to protect (base64). Default: a generated sample.")
    reveal_passwords: bool = False


_pdf_demo_files: Dict[str, bytes] = {}


@router.post("/api/pdf-demo/run", tags=["Demo"], summary="Move a PDF from legacy to hybrid to post-quantum protection")
def run_pdf_demo(req: PdfDemoRequest) -> Dict[str, Any]:
    import base64
    import os
    import tempfile

    from crypto_agility.pdf_demo import run_demo

    plain = None
    if req.pdf_base64:
        try:
            plain = base64.b64decode(req.pdf_base64, validate=True)
        except Exception:
            raise HTTPException(status_code=400, detail="pdf_base64 is not valid base64.")
        if len(plain) > 10 * 1024 * 1024 or not plain.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail="Upload a PDF file of at most 10 MB.")
    with tempfile.TemporaryDirectory() as tmp:
        try:
            report = run_demo(plain, tmp, reveal_passwords=req.reveal_passwords)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Could not process the PDF: {exc}")
        _pdf_demo_files.clear()
        for name in os.listdir(tmp):
            with open(os.path.join(tmp, name), "rb") as fh:
                _pdf_demo_files[name] = fh.read()
    for stage in report["stages"]:
        stage["files"] = [os.path.basename(f) for f in stage.get("files", [])]
    report["downloads"] = sorted(_pdf_demo_files)
    return report


@router.get("/api/pdf-demo/files/{name}", tags=["Demo"], summary="Download a file produced by the last PDF demo run")
def download_pdf_demo_file(name: str):
    from fastapi.responses import Response

    if name not in _pdf_demo_files:
        raise HTTPException(status_code=404, detail="Unknown file; run the PDF demo first.")
    media = "application/pdf" if name.endswith(".pdf") else "application/json"
    return Response(_pdf_demo_files[name], media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})
