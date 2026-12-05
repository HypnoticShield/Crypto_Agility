"""
Migration Executors (M8).

Adapter Pattern: the orchestrator talks to an abstract `Executor`; `KubernetesExecutor`
adapts that interface onto the Kubernetes API. All Kubernetes-specific code lives here.

A migration change is deliberately narrow: it switches a workload's crypto profile by
patching the CRYPTO_PROFILE environment variable and the `crypto.agility/capability` label
of a Deployment. Kubernetes then performs a rolling update. Nothing else can be mutated.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import time
from datetime import timezone
from typing import Any, Dict, List, Optional, Protocol

from pydantic import BaseModel, Field

from crypto_agility.config import settings
from crypto_agility.planning import PROFILE_LADDER

logger = logging.getLogger(__name__)

PROFILE_ENV = "CRYPTO_PROFILE"
PROFILE_LABEL = "crypto.agility/capability"
FAULT_ENV = "FAULT_MODE"
WORKLOAD_ROLE_LABEL = ("role", "workload")
ALLOWED_FAULTS = {"none", "error", "latency"}


class MigrationChange(BaseModel):
    """An approved change: move one service to a new crypto profile."""

    service: str
    namespace: str = Field(default_factory=lambda: settings.TESTBED_NAMESPACE)
    to_profile: str
    fault_injection: Optional[str] = Field(
        None, description="Test-only: 'error' or 'latency' makes the new version misbehave (demo of rollback)"
    )


class ValidationResult(BaseModel):
    ok: bool
    reasons: List[str] = Field(default_factory=list)


class Snapshot(BaseModel):
    """Everything needed to restore a workload to how it was before a change."""

    service: str
    namespace: str
    crypto_profile: Optional[str] = None
    label_profile: Optional[str] = None
    fault_mode: Optional[str] = None
    generation: Optional[int] = None
    captured_at: datetime.datetime = Field(default_factory=lambda: datetime.datetime.now(timezone.utc))


class RolloutStatus(BaseModel):
    ready: bool
    message: str
    replicas: int = 0
    updated_replicas: int = 0
    available_replicas: int = 0


class Executor(Protocol):
    """Interface every executor implements (see master spec, section 11)."""

    async def validate(self, change: MigrationChange) -> ValidationResult: ...
    async def snapshot(self, change: MigrationChange) -> Snapshot: ...
    async def apply(self, change: MigrationChange) -> None: ...
    async def wait_rollout(self, service: str, namespace: str) -> RolloutStatus: ...
    async def rollback(self, snapshot: Snapshot) -> None: ...


class ExecutorError(RuntimeError):
    pass


class KubernetesExecutor:
    """
    Executor for the Kubernetes testbed.

    Safety rails:
    - only the configured testbed namespace can be touched;
    - only Deployments labelled role=workload can be touched;
    - only the CRYPTO_PROFILE / FAULT_MODE env vars and the capability label are patched.
    """

    def __init__(
        self,
        apps_api: Any = None,
        allowed_namespace: Optional[str] = None,
        rollout_timeout: Optional[int] = None,
        poll_interval: float = 2.0,
    ):
        self.allowed_namespace = allowed_namespace or settings.TESTBED_NAMESPACE
        self.rollout_timeout = settings.ROLLOUT_TIMEOUT_SECONDS if rollout_timeout is None else rollout_timeout
        self.poll_interval = poll_interval
        self._apps = apps_api

    # -- Kubernetes client wiring -------------------------------------------------
    @property
    def apps(self) -> Any:
        if self._apps is None:
            from kubernetes import client, config

            try:
                config.load_incluster_config()
            except Exception:
                config.load_kube_config()
            self._apps = client.AppsV1Api()
        return self._apps

    def available(self) -> bool:
        try:
            self.apps.list_namespaced_deployment(namespace=self.allowed_namespace, limit=1)
            return True
        except Exception as exc:
            logger.warning(f"Kubernetes API not reachable: {exc}")
            return False

    # -- helpers ------------------------------------------------------------------
    def _read(self, name: str, namespace: str):
        return self.apps.read_namespaced_deployment(name=name, namespace=namespace)

    @staticmethod
    def _container(deployment):
        containers = deployment.spec.template.spec.containers or []
        if not containers:
            raise ExecutorError(f"Deployment {deployment.metadata.name} has no containers")
        return containers[0]

    @staticmethod
    def _env_value(container, key: str) -> Optional[str]:
        for env in container.env or []:
            if env.name == key:
                return env.value
        return None

    def _patch(self, name: str, namespace: str, container_name: str, env: Dict[str, str], label: Optional[str]) -> None:
        body: Dict[str, Any] = {
            "spec": {
                "template": {
                    "spec": {
                        "containers": [
                            {"name": container_name, "env": [{"name": k, "value": v} for k, v in env.items()]}
                        ]
                    }
                }
            }
        }
        if label:
            body["metadata"] = {"labels": {PROFILE_LABEL: label}}
            body["spec"]["template"]["metadata"] = {"labels": {PROFILE_LABEL: label}}
        # strategic merge patch merges container env entries by name
        self.apps.patch_namespaced_deployment(name=name, namespace=namespace, body=body)

    # -- Executor interface ---------------------------------------------------------
    async def validate(self, change: MigrationChange) -> ValidationResult:
        reasons: List[str] = []
        if change.namespace != self.allowed_namespace:
            reasons.append(
                f"Namespace '{change.namespace}' is not the approved testbed namespace '{self.allowed_namespace}'."
            )
        if change.to_profile.upper() not in PROFILE_LADDER:
            reasons.append(f"Unknown target profile '{change.to_profile}'.")
        if change.fault_injection and change.fault_injection not in ALLOWED_FAULTS:
            reasons.append(f"Unknown fault injection mode '{change.fault_injection}'.")
        if change.fault_injection and change.fault_injection != "none" and not settings.ALLOW_FAULT_INJECTION:
            reasons.append("Fault injection is disabled (ALLOW_FAULT_INJECTION=false).")
        if reasons:
            return ValidationResult(ok=False, reasons=reasons)
        try:
            dep = await asyncio.to_thread(self._read, change.service, change.namespace)
        except Exception as exc:
            return ValidationResult(ok=False, reasons=[f"Deployment '{change.service}' not readable: {exc}"])
        labels = dep.metadata.labels or {}
        key, value = WORKLOAD_ROLE_LABEL
        if labels.get(key) != value:
            reasons.append(f"Deployment '{change.service}' is not labelled {key}={value}; refusing to modify it.")
        return ValidationResult(ok=not reasons, reasons=reasons)

    async def snapshot(self, change: MigrationChange) -> Snapshot:
        dep = await asyncio.to_thread(self._read, change.service, change.namespace)
        container = self._container(dep)
        return Snapshot(
            service=change.service,
            namespace=change.namespace,
            crypto_profile=self._env_value(container, PROFILE_ENV),
            label_profile=(dep.metadata.labels or {}).get(PROFILE_LABEL),
            fault_mode=self._env_value(container, FAULT_ENV),
            generation=dep.metadata.generation,
        )

    async def apply(self, change: MigrationChange) -> None:
        dep = await asyncio.to_thread(self._read, change.service, change.namespace)
        container = self._container(dep)
        env = {PROFILE_ENV: change.to_profile.upper(), FAULT_ENV: change.fault_injection or "none"}
        logger.info(f"Patching {change.namespace}/{change.service}: {env}")
        await asyncio.to_thread(
            self._patch, change.service, change.namespace, container.name, env, change.to_profile.upper()
        )

    async def wait_rollout(self, service: str, namespace: str) -> RolloutStatus:
        deadline = time.monotonic() + self.rollout_timeout
        status = RolloutStatus(ready=False, message="not checked")
        while True:
            dep = await asyncio.to_thread(self._read, service, namespace)
            desired = dep.spec.replicas or 0
            st = dep.status
            updated = st.updated_replicas or 0
            available = st.available_replicas or 0
            observed = st.observed_generation or 0
            ready = observed >= (dep.metadata.generation or 0) and updated == desired and available == desired
            status = RolloutStatus(
                ready=ready,
                message="rollout complete" if ready else f"{updated}/{desired} updated, {available} available",
                replicas=desired,
                updated_replicas=updated,
                available_replicas=available,
            )
            if ready or time.monotonic() >= deadline:
                if not ready:
                    status.message = f"rollout timed out after {self.rollout_timeout}s ({status.message})"
                return status
            await asyncio.sleep(self.poll_interval)

    async def rollback(self, snapshot: Snapshot) -> None:
        dep = await asyncio.to_thread(self._read, snapshot.service, snapshot.namespace)
        container = self._container(dep)
        env = {
            PROFILE_ENV: snapshot.crypto_profile or "LEGACY",
            FAULT_ENV: snapshot.fault_mode or "none",
        }
        logger.info(f"Rolling back {snapshot.namespace}/{snapshot.service} to {env}")
        await asyncio.to_thread(
            self._patch,
            snapshot.service,
            snapshot.namespace,
            container.name,
            env,
            snapshot.label_profile or snapshot.crypto_profile,
        )
