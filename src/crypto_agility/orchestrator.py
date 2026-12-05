"""
Closed-Loop Orchestrator (M9).

Owns the migration workflow. For every planned step:

    compatibility validation -> policy validation -> rollback snapshot -> telemetry baseline
    -> execute -> observe -> healthy?
        yes: mark COMPLETED, continue
        no:  mark FAILED, stop further migration, roll back, wait for recovery,
             verify health, record rollback, mark ROLLED_BACK

Every lifecycle change goes through the state machine (illegal moves raise), and every decision
is recorded as an ExecutionEvent so the timeline can be reconstructed afterwards.

The orchestrator only depends on interfaces (Planner, Executor, TelemetryProvider, Recorder),
so the same code drives the Kubernetes testbed, the digital twin and the experiments.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable, Dict, List, Optional, Protocol

from pydantic import BaseModel, Field

from crypto_agility.compatibility import compatibility_engine
from crypto_agility.config import settings
from crypto_agility.executor import Executor, MigrationChange, Snapshot
from crypto_agility.planning import MigrationPlan, Planner, PlanningState, rung
from crypto_agility.policy import SafetyPolicy
from crypto_agility.state_machine import MigrationState as S
from crypto_agility.state_machine import state_machine
from crypto_agility.telemetry import TelemetryProvider, TelemetrySample

logger = logging.getLogger(__name__)


class FaultInjection(BaseModel):
    """Test-only: make the first matching step misbehave to demonstrate rollback."""

    service: str
    mode: str = "error"  # error | latency
    on_profile: Optional[str] = None  # only when moving to this profile (any if None)


class StepRecord(BaseModel):
    order: int
    service: str
    from_profile: str
    to_profile: str
    status: str  # COMPLETED, BLOCKED, ROLLED_BACK, FAILED, SKIPPED
    detail: str = ""


class RunResult(BaseModel):
    plan_id: str
    planner: str
    status: str  # COMPLETED, BLOCKED, ROLLED_BACK, FAILED
    steps: List[StepRecord] = Field(default_factory=list)
    compatibility_blocks: int = 0
    rollbacks: int = 0
    message: str = ""


class LoopResult(BaseModel):
    planner: str
    success: bool
    runs: List[RunResult] = Field(default_factory=list)
    replans: int = 0
    compatibility_blocks: int = 0
    rollbacks: int = 0
    steps_executed: int = 0
    message: str = ""


# --- Recording ------------------------------------------------------------------------


class Recorder(Protocol):
    def start_plan(self, plan: MigrationPlan) -> str: ...
    def finish_plan(self, plan_id: str, status: str, summary: Dict[str, Any]) -> None: ...
    def step_result(self, plan_id: str, order: int, status: str, detail: str) -> None: ...
    def transition(self, service: str, from_state: str, to_state: str, reason: str) -> None: ...
    def profile_changed(self, service: str, profile: str) -> None: ...
    def telemetry(self, plan_id: str, order: int, service: str, kind: str, sample: TelemetrySample, verdict: Optional[str]) -> None: ...
    def rollback(self, plan_id: str, service: str, reason: str, snapshot: Optional[Snapshot], verified: bool) -> None: ...
    def event(self, plan_id: Optional[str], service: Optional[str], event_type: str, message: str, details: Optional[Dict[str, Any]] = None) -> None: ...


class InMemoryRecorder:
    """Keeps everything in lists; used by the digital twin, experiments and unit tests."""

    def __init__(self):
        self.events: List[Dict[str, Any]] = []
        self.transitions: List[tuple] = []
        self.rollbacks: List[Dict[str, Any]] = []
        self.telemetry_samples: List[Dict[str, Any]] = []
        self.plans: Dict[str, Dict[str, Any]] = {}

    def start_plan(self, plan: MigrationPlan) -> str:
        plan_id = str(uuid.uuid4())
        self.plans[plan_id] = {"planner": plan.planner, "status": "RUNNING", "steps": {}}
        return plan_id

    def finish_plan(self, plan_id, status, summary):
        self.plans[plan_id].update(status=status, summary=summary)

    def step_result(self, plan_id, order, status, detail):
        self.plans[plan_id]["steps"][order] = (status, detail)

    def transition(self, service, from_state, to_state, reason):
        self.transitions.append((service, from_state, to_state, reason))

    def profile_changed(self, service, profile):
        pass

    def telemetry(self, plan_id, order, service, kind, sample, verdict):
        self.telemetry_samples.append({"service": service, "kind": kind, "verdict": verdict, **sample.as_dict()})

    def rollback(self, plan_id, service, reason, snapshot, verified):
        self.rollbacks.append({"service": service, "reason": reason, "verified": verified})

    def event(self, plan_id, service, event_type, message, details=None):
        self.events.append({"plan_id": plan_id, "service": service, "type": event_type, "message": message, "details": details or {}})


class DatabaseRecorder:
    """Persists plans, steps, transitions, telemetry, rollbacks and the event timeline (PostgreSQL)."""

    def __init__(self, db):
        self.db = db
        self._seq = 0

    def _service(self, name: str):
        from crypto_agility.models import Service

        return self.db.query(Service).filter(Service.name == name).first()

    def start_plan(self, plan: MigrationPlan) -> str:
        from crypto_agility.models import MigrationPlanRecord, MigrationStepRecord

        rec = MigrationPlanRecord(
            planner=plan.planner,
            target_profile=plan.target_profile,
            status="RUNNING",
            warnings=plan.warnings,
            unplanned=plan.unplanned,
        )
        self.db.add(rec)
        self.db.flush()
        for step in plan.steps:
            self.db.add(
                MigrationStepRecord(
                    plan_id=rec.id,
                    order=step.order,
                    service_name=step.service,
                    from_profile=step.from_profile,
                    to_profile=step.to_profile,
                    reason=step.reason,
                )
            )
        self.db.commit()
        return rec.id

    def finish_plan(self, plan_id, status, summary):
        import datetime

        from crypto_agility.models import MigrationPlanRecord

        rec = self.db.get(MigrationPlanRecord, plan_id)
        rec.status = status
        rec.summary = summary
        rec.finished_at = datetime.datetime.now(datetime.timezone.utc)
        self.db.commit()

    def step_result(self, plan_id, order, status, detail):
        from crypto_agility.models import MigrationStepRecord

        step = (
            self.db.query(MigrationStepRecord)
            .filter(MigrationStepRecord.plan_id == plan_id, MigrationStepRecord.order == order)
            .first()
        )
        if step:
            step.status = status
            step.result = detail
            self.db.commit()

    def transition(self, service, from_state, to_state, reason):
        from crypto_agility.models import StateTransitionHistory

        svc = self._service(service)
        if svc is None:
            return
        svc.migration_state = to_state
        self.db.add(StateTransitionHistory(service_id=svc.id, from_state=from_state, to_state=to_state, reason=reason[:255]))
        self.db.commit()

    def profile_changed(self, service, profile):
        svc = self._service(service)
        if svc is not None:
            svc.crypto_profile = profile
            self.db.commit()

    def telemetry(self, plan_id, order, service, kind, sample, verdict):
        from crypto_agility.models import TelemetrySnapshot

        self.db.add(
            TelemetrySnapshot(plan_id=plan_id, step_order=order, service_name=service, kind=kind, metrics=sample.as_dict(), verdict=verdict)
        )
        self.db.commit()

    def rollback(self, plan_id, service, reason, snapshot, verified):
        from crypto_agility.models import RollbackEvent

        self.db.add(
            RollbackEvent(
                plan_id=plan_id,
                service_name=service,
                reason=reason,
                snapshot=snapshot.model_dump(mode="json") if snapshot else {},
                verified=verified,
            )
        )
        self.db.commit()

    def event(self, plan_id, service, event_type, message, details=None):
        from crypto_agility.models import ExecutionEvent

        self._seq += 1
        self.db.add(
            ExecutionEvent(plan_id=plan_id, seq=self._seq, service_name=service, event_type=event_type, message=message, details=details or {})
        )
        self.db.commit()


# --- Orchestrator ---------------------------------------------------------------------


class Orchestrator:
    def __init__(
        self,
        executor: Executor,
        telemetry: TelemetryProvider,
        recorder: Optional[Recorder] = None,
        policy: Optional[SafetyPolicy] = None,
        namespace: Optional[str] = None,
        fault: Optional[FaultInjection] = None,
    ):
        self.executor = executor
        self.telemetry = telemetry
        self.recorder = recorder or InMemoryRecorder()
        self.policy = policy or SafetyPolicy.load()
        self.namespace = namespace or settings.TESTBED_NAMESPACE
        self.fault = fault
        self.states: Dict[str, str] = {}

    # -- helpers --------------------------------------------------------------------
    def _move(self, service: str, target: S, reason: str, plan_id: Optional[str] = None) -> None:
        current = self.states.get(service, S.DISCOVERED.value)
        new = state_machine.transition(current, target.value, reason)  # raises on illegal moves
        self.states[service] = new.value
        self.recorder.transition(service, current, new.value, reason)
        self.recorder.event(plan_id, service, "STATE", f"{service}: {current} -> {new.value}. {reason}")

    def _fault_for(self, service: str, to_profile: str) -> Optional[str]:
        f = self.fault
        if f and f.service == service and (f.on_profile is None or f.on_profile.upper() == to_profile):
            self.fault = None  # one-shot
            return f.mode
        return None

    # -- one plan -------------------------------------------------------------------
    async def execute_plan(self, plan: MigrationPlan, state: PlanningState) -> RunResult:
        for s in state.services:
            self.states.setdefault(s.name, s.migration_state.upper())
        profiles = {s.name: s.crypto_profile.upper() for s in state.services}
        window = self.policy.observation_window_seconds

        plan_id = self.recorder.start_plan(plan)
        result = RunResult(plan_id=plan_id, planner=plan.planner, status="COMPLETED")
        self.recorder.event(
            plan_id, None, "PLAN",
            f"Plan from '{plan.planner}' planner with {len(plan.steps)} step(s) towards {plan.target_profile}.",
            {"steps": [s.model_dump() for s in plan.steps], "warnings": plan.warnings, "unplanned": plan.unplanned},
        )

        for step in plan.steps:
            svc = step.service
            current = profiles.get(svc, step.from_profile)
            record = StepRecord(order=step.order, service=svc, from_profile=current, to_profile=step.to_profile, status="SKIPPED")

            if rung(current) >= rung(step.to_profile):
                record.detail = f"{svc} is already {current}; nothing to do."
                self.recorder.step_result(plan_id, step.order, "SKIPPED", record.detail)
                result.steps.append(record)
                continue

            current_state = self.states.get(svc, S.DISCOVERED.value)
            if current_state != S.PLANNED.value and not state_machine.can_transition(current_state, S.PLANNED.value):
                reason = f"{svc} is in state {current_state}, which cannot be re-planned automatically; manual reset required."
                record.status, record.detail = "BLOCKED", reason
                self.recorder.step_result(plan_id, step.order, "BLOCKED", reason)
                self.recorder.event(plan_id, svc, "BLOCKED", reason)
                result.steps.append(record)
                result.status, result.message = "BLOCKED", reason
                break
            if current_state != S.PLANNED.value:
                self._move(svc, S.PLANNED, f"Step {step.order}: {current} -> {step.to_profile} ({plan.planner} planner).", plan_id)
            self._move(svc, S.VALIDATING, "Running compatibility, executor and policy checks.", plan_id)

            # 1. compatibility validation (against what the inventory knows)
            callers = [{"name": s, "crypto_profile": profiles[s]} for s, t in state.dependencies if t == svc]
            targets = [{"name": t, "crypto_profile": profiles[t]} for s, t in state.dependencies if s == svc]
            compat = compatibility_engine.validate_proposed_migration(svc, current, step.to_profile, callers, targets)
            self.recorder.event(
                plan_id, svc, "COMPATIBILITY",
                "Compatible with every caller and dependency." if compat.is_safe else "Blocked: " + " | ".join(compat.blockers),
                {"blockers": compat.blockers, "warnings": compat.warnings},
            )

            # 2. executor validation + rollback snapshot + telemetry availability
            change = MigrationChange(
                service=svc, namespace=self.namespace, to_profile=step.to_profile, fault_injection=None
            )
            exec_check = await self.executor.validate(change)
            snapshot: Optional[Snapshot] = None
            if exec_check.ok:
                try:
                    snapshot = await self.executor.snapshot(change)
                except Exception as exc:
                    exec_check.reasons.append(f"Snapshot failed: {exc}")
            telemetry_ok = await self.telemetry.available()

            # 3. safety policy decides
            decision = self.policy.check_preconditions(
                compatibility_ok=compat.is_safe,
                compatibility_blockers=compat.blockers,
                snapshot_available=snapshot is not None,
                telemetry_available=telemetry_ok,
                executor_ok=exec_check.ok,
                executor_reasons=exec_check.reasons,
            )
            if not decision.allowed:
                reason = " | ".join(decision.reasons)
                self._move(svc, S.BLOCKED, reason, plan_id)
                record.status, record.detail = "BLOCKED", reason
                self.recorder.step_result(plan_id, step.order, "BLOCKED", reason)
                result.steps.append(record)
                result.status = "BLOCKED"
                result.compatibility_blocks += 0 if compat.is_safe else 1
                result.message = f"Step {step.order} ({svc} -> {step.to_profile}) blocked; migration stopped for re-planning."
                break
            self.recorder.event(plan_id, svc, "POLICY", "Preconditions met: compatible, snapshot captured, telemetry and executor available.",
                                {"snapshot": snapshot.model_dump(mode="json") if snapshot else None})

            # 4. baseline, execute, observe
            baseline = await self.telemetry.capture(svc, window)
            self.recorder.telemetry(plan_id, step.order, svc, "baseline", baseline, None)

            change.fault_injection = self._fault_for(svc, step.to_profile)
            if change.fault_injection:
                self.recorder.event(plan_id, svc, "FAULT_INJECTION", f"Test-only fault '{change.fault_injection}' injected into this rollout.")
            self._move(svc, S.MIGRATING, f"Applying {step.to_profile} via executor.", plan_id)
            failure_reasons: List[str] = []
            try:
                await self.executor.apply(change)
                rollout = await self.executor.wait_rollout(svc, self.namespace)
                if not rollout.ready:
                    failure_reasons.append(rollout.message)
            except Exception as exc:
                failure_reasons.append(f"Executor error: {exc}")

            observed: Optional[TelemetrySample] = None
            if not failure_reasons:
                self._move(svc, S.MONITORING, f"Observing telemetry for {window}s.", plan_id)
                await self.telemetry.wait(window)
                observed = await self.telemetry.capture(svc, window)
                assessment = self.policy.assess(baseline, observed)
                self.recorder.telemetry(plan_id, step.order, svc, "observation", observed, assessment.verdict.value)
                self.recorder.event(plan_id, svc, "TELEMETRY", f"{assessment.verdict.value}: " + " ".join(assessment.reasons), observed.as_dict())
                if not assessment.acceptable(self.policy):
                    failure_reasons.extend(assessment.reasons)

            if not failure_reasons:
                self._move(svc, S.COMPLETED, f"Verified healthy at {step.to_profile}.", plan_id)
                profiles[svc] = step.to_profile
                self.recorder.profile_changed(svc, step.to_profile)
                record.status, record.detail = "COMPLETED", f"{svc} now {step.to_profile}."
                self.recorder.step_result(plan_id, step.order, "COMPLETED", record.detail)
                result.steps.append(record)
                continue

            # 5. unhealthy: stop, roll back, verify recovery
            reason = " | ".join(failure_reasons)
            self._move(svc, S.FAILED, reason, plan_id)
            self.recorder.event(plan_id, svc, "STOP", "Further migration stopped.")
            self._move(svc, S.ROLLBACK_PENDING, "Rollback scheduled from snapshot.", plan_id)
            self._move(svc, S.ROLLING_BACK, f"Restoring {snapshot.crypto_profile if snapshot else 'previous'} profile.", plan_id)
            verified = False
            try:
                await self.executor.rollback(snapshot)
                rb_rollout = await self.executor.wait_rollout(svc, self.namespace)
                await self.telemetry.wait(window)
                recovery = await self.telemetry.capture(svc, window)
                rec_assessment = self.policy.assess(baseline, recovery)
                self.recorder.telemetry(plan_id, step.order, svc, "recovery", recovery, rec_assessment.verdict.value)
                verified = rb_rollout.ready and rec_assessment.acceptable(self.policy)
                self.recorder.event(plan_id, svc, "RECOVERY", f"Recovery {rec_assessment.verdict.value}: " + " ".join(rec_assessment.reasons), recovery.as_dict())
            except Exception as exc:
                self.recorder.event(plan_id, svc, "RECOVERY", f"Rollback error: {exc}")

            self.recorder.rollback(plan_id, svc, reason, snapshot, verified)
            result.rollbacks += 1
            if verified:
                self._move(svc, S.ROLLED_BACK, "Previous configuration restored and verified healthy.", plan_id)
                record.status, record.detail = "ROLLED_BACK", reason
                result.status = "ROLLED_BACK"
                result.message = f"{svc} regressed after moving to {step.to_profile} and was rolled back: {reason}"
            else:
                self._move(svc, S.FAILED, "Rollback could not be verified; manual intervention required.", plan_id)
                record.status, record.detail = "FAILED", reason
                result.status = "FAILED"
                result.message = f"{svc} rollback not verified; manual intervention required."
            self.recorder.step_result(plan_id, step.order, record.status, reason)
            result.steps.append(record)
            break

        if result.status == "COMPLETED":
            result.message = f"All {sum(1 for s in result.steps if s.status == 'COMPLETED')} step(s) completed and verified."
        self.recorder.event(plan_id, None, "RESULT", result.message)
        self.recorder.finish_plan(plan_id, result.status, result.model_dump(exclude={"steps"}))
        return result

    # -- closed loop with re-planning --------------------------------------------------
    async def run_closed_loop(
        self,
        planner: Planner,
        get_state: Callable[[Dict[str, str]], PlanningState],
        refresh_inventory: Optional[Callable[[], None]] = None,
        max_replans: int = 2,
    ) -> LoopResult:
        """
        Plan, execute, and after a rollback or block: re-discover, re-plan and continue.
        `get_state(states)` returns the current PlanningState given the orchestrator's FSM states.
        """
        loop = LoopResult(planner=planner.name, success=False)
        while True:
            state = get_state(dict(self.states))
            state.services = [
                s.model_copy(update={"migration_state": self.states.get(s.name, s.migration_state)}) for s in state.services
            ]
            plan = planner.generate_plan(state)
            if not plan.steps:
                remaining = [s.name for s in state.services if rung(s.crypto_profile) < rung(state.target_profile)]
                loop.success = not remaining
                loop.message = "All services reached the target profile." if not remaining else (
                    "No safe step left for: " + ", ".join(remaining)
                )
                break
            run = await self.execute_plan(plan, state)
            loop.runs.append(run)
            loop.compatibility_blocks += run.compatibility_blocks
            loop.rollbacks += run.rollbacks
            loop.steps_executed += sum(1 for s in run.steps if s.status in ("COMPLETED", "ROLLED_BACK", "FAILED"))
            if run.status == "FAILED":
                loop.message = run.message
                break
            if run.status in ("ROLLED_BACK", "BLOCKED"):
                if loop.replans >= max_replans:
                    loop.message = f"Stopped after {loop.replans} re-plan(s): {run.message}"
                    break
                loop.replans += 1
                if refresh_inventory:
                    refresh_inventory()
                    self.recorder.event(None, None, "REDISCOVER", "Inventory refreshed from the environment before re-planning.")
                self.recorder.event(None, None, "REPLAN", f"Re-planning after: {run.message}")
                continue
            if not any(s.status == "COMPLETED" for s in run.steps):
                loop.message = "Plan made no progress."
                break
            # COMPLETED with progress: go round once more; an empty plan means we are done
        return loop
