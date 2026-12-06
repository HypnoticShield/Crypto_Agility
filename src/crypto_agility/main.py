import logging
from typing import List, Optional
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.orm import Session

from crypto_agility.config import settings
from crypto_agility.database import check_db_health, get_db, Base, engine
from crypto_agility.models import (
    Environment,
    Service,
    ServiceEndpoint,
    CryptoObservation,
    Dependency,
    StateTransitionHistory,
)
from crypto_agility.schemas import (
    HealthResponse,
    DiscoveryReportSchema,
    ServiceInventoryResponse,
    StateTransitionRequest,
    StateTransitionResponse,
    CompatibilityCheckRequest,
    MigrationValidationRequest,
)
from crypto_agility.discovery import discovery_engine
from crypto_agility.inventory import inventory_service
from crypto_agility.graph import (
    graph_engine,
    GraphAnalysisReport,
    ServiceImpactAnalysis,
    CytoscapeGraphElements,
)
from crypto_agility.compatibility import (
    compatibility_engine,
    CompatibilityEvaluation,
    MigrationSafetyCheck,
)
from crypto_agility.state_machine import (
    state_machine,
    MigrationState,
    InvalidStateTransitionError,
)

# Configure basic logging
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("crypto_agility")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan manager for startup and shutdown hooks."""
    logger.info(
        f"Starting {settings.APP_NAME} v{settings.APP_VERSION} ({settings.ENVIRONMENT})"
    )
    try:
        if check_db_health():
            Base.metadata.create_all(bind=engine)
    except Exception as exc:
        logger.warning(f"Skipping startup table auto-creation: {exc}")
    yield
    logger.info(f"Shutting down {settings.APP_NAME}")


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Dependency-aware closed-loop cryptographic and TLS migration orchestrator.",
    lifespan=lifespan,
)

# M7-M11 routes (planning, telemetry, orchestration, experiments, demos) live in their own modules
from crypto_agility.routes_migration import router as migration_router  # noqa: E402

app.include_router(migration_router)

# Insights: quantum risk, RL explainability, chaos mode, compliance report, real PQC lab
from crypto_agility.routes_insights import router as insights_router  # noqa: E402

app.include_router(insights_router)

# Enable CORS for React frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["System"],
    summary="System Health Check",
)
def get_health() -> HealthResponse:
    db_ok = check_db_health()
    status_str = "healthy" if db_ok else "degraded"

    return HealthResponse(
        status=status_str,
        app_name=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.ENVIRONMENT,
        database_connected=db_ok,
    )


@app.get("/", tags=["System"], summary="Root status")
def root():
    return {
        "app": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "status": "online",
        "docs": "/docs",
    }


# --- Discovery & Inventory REST Endpoints (M4) ---


@app.post(
    "/api/discovery/trigger",
    response_model=DiscoveryReportSchema,
    tags=["Discovery"],
    summary="Trigger Service & TLS Discovery",
)
def trigger_discovery(
    namespace: str = Query("crypto-testbed", description="Target Kubernetes namespace"),
    environment: str = Query("local-k8s", description="Environment identifier"),
    persist: bool = Query(True, description="Whether to persist results into PostgreSQL inventory"),
    db: Session = Depends(get_db),
) -> DiscoveryReportSchema:
    report = discovery_engine.discover_all(
        namespace=namespace, environment_name=environment
    )
    if persist:
        # In simulation the report holds static testbed defaults (all LEGACY), so a rescan must not
        # undo migrations that already ran on the digital twin.
        simulated = settings.EXECUTION_MODE == "simulation"
        inventory_service.sync_discovery_report(db, report, keep_profiles=simulated)
        if simulated:
            from crypto_agility.routes_migration import refresh_from_twin

            refresh_from_twin(db)
    return report


@app.get(
    "/api/inventory/services",
    response_model=List[ServiceInventoryResponse],
    tags=["Inventory"],
    summary="List Discovered Service Inventory",
)
def list_inventory(db: Session = Depends(get_db)) -> List[ServiceInventoryResponse]:
    return inventory_service.list_services(db)


@app.get(
    "/api/inventory/services/{service_id}",
    response_model=ServiceInventoryResponse,
    tags=["Inventory"],
    summary="Get Service Inventory Details",
)
def get_service_inventory(
    service_id: str, db: Session = Depends(get_db)
) -> ServiceInventoryResponse:
    svc = inventory_service.get_service_by_id(db, service_id)
    if not svc:
        raise HTTPException(status_code=404, detail=f"Service '{service_id}' not found in inventory")
    return svc


# --- Dependency Graph REST Endpoints (M5) ---


@app.get(
    "/api/graph",
    response_model=GraphAnalysisReport,
    tags=["Dependency Graph"],
    summary="Analyze and Export Dependency Graph",
)
def get_dependency_graph(db: Session = Depends(get_db)) -> GraphAnalysisReport:
    G = graph_engine.build_graph_from_db(db)
    return graph_engine.generate_full_report(G)


@app.get(
    "/api/graph/cytoscape",
    response_model=CytoscapeGraphElements,
    tags=["Dependency Graph"],
    summary="Get Cytoscape Elements Only",
)
def get_cytoscape_elements(db: Session = Depends(get_db)) -> CytoscapeGraphElements:
    G = graph_engine.build_graph_from_db(db)
    return graph_engine.export_cytoscape(G)


@app.get(
    "/api/graph/impact/{service_id}",
    response_model=ServiceImpactAnalysis,
    tags=["Dependency Graph"],
    summary="Service Impact Analysis",
)
def get_service_impact(
    service_id: str, db: Session = Depends(get_db)
) -> ServiceImpactAnalysis:
    G = graph_engine.build_graph_from_db(db)
    try:
        return graph_engine.analyze_service_impact(G, service_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


# --- Compatibility Engine Endpoints (M6) ---


@app.post(
    "/api/compatibility/evaluate-pair",
    response_model=CompatibilityEvaluation,
    tags=["Compatibility"],
    summary="Evaluate Point-to-Point Cryptographic Compatibility",
)
def evaluate_compatibility_pair(req: CompatibilityCheckRequest) -> CompatibilityEvaluation:
    return compatibility_engine.evaluate_pair(
        source_name=req.source_name or "client-service",
        source_capability=req.source_capability,
        target_name=req.target_name or "target-service",
        target_capability=req.target_capability,
    )


@app.post(
    "/api/compatibility/validate-service/{service_id}",
    response_model=MigrationSafetyCheck,
    tags=["Compatibility"],
    summary="Validate Proposed Service Migration Safety",
)
def validate_service_migration(
    service_id: str,
    req: MigrationValidationRequest,
    db: Session = Depends(get_db),
) -> MigrationSafetyCheck:
    svc = db.query(Service).filter(Service.id == service_id).first()
    if not svc:
        raise HTTPException(status_code=404, detail=f"Service '{service_id}' not found.")

    # Collect upstream callers
    incoming_deps = db.query(Dependency).filter(Dependency.target_service_id == svc.id).all()
    upstream_callers = [
        {"name": dep.source_service.name, "crypto_profile": dep.source_service.crypto_profile}
        for dep in incoming_deps
        if dep.source_service
    ]

    # Collect downstream dependencies
    downstream_deps = db.query(Dependency).filter(Dependency.source_service_id == svc.id).all()
    downstream_targets = [
        {"name": dep.target_service.name, "crypto_profile": dep.target_service.crypto_profile}
        for dep in downstream_deps
        if dep.target_service
    ]

    return compatibility_engine.validate_proposed_migration(
        service_name=svc.name,
        current_capability=svc.crypto_profile,
        proposed_capability=req.proposed_capability,
        upstream_callers=upstream_callers,
        downstream_targets=downstream_targets,
    )


# --- State Machine Transition Endpoints (M6) ---


@app.post(
    "/api/services/{service_id}/transition",
    response_model=StateTransitionResponse,
    tags=["State Machine"],
    summary="Transition Service Migration State",
    description="Explicitly transitions a service's lifecycle state, verifying state machine constraints and persisting history.",
)
def transition_service_state(
    service_id: str,
    req: StateTransitionRequest,
    db: Session = Depends(get_db),
) -> StateTransitionResponse:
    svc = db.query(Service).filter(Service.id == service_id).first()
    if not svc:
        raise HTTPException(status_code=404, detail=f"Service '{service_id}' not found.")

    previous_state = svc.migration_state
    try:
        new_state = state_machine.transition(
            current_state=previous_state,
            target_state=req.target_state,
            reason=req.reason,
        )
    except InvalidStateTransitionError as err:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(err),
        )

    # Persist state update and transition audit record
    svc.migration_state = new_state.value
    transition_record = StateTransitionHistory(
        service_id=svc.id,
        from_state=previous_state,
        to_state=new_state.value,
        reason=req.reason,
    )
    db.add(transition_record)
    db.commit()

    return StateTransitionResponse(
        service_id=svc.id,
        service_name=svc.name,
        previous_state=previous_state,
        current_state=new_state.value,
        success=True,
        reason=req.reason,
    )
