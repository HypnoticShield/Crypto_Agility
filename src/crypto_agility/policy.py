"""
Safety Policy (M9).

A small, deterministic rule set loaded from YAML. It answers two questions:
1. May this step start?   (preconditions: compatibility, rollback snapshot, telemetry, executor)
2. Is the result healthy? (post-change telemetry compared with the pre-change baseline)

Planners (including RL) can never bypass it: the orchestrator calls it for every step.
"""

from __future__ import annotations

import os
from enum import Enum
from typing import List, Optional

import yaml
from pydantic import BaseModel, Field

from crypto_agility.config import settings
from crypto_agility.telemetry import TelemetrySample


class HealthVerdict(str, Enum):
    HEALTHY = "HEALTHY"
    UNHEALTHY = "UNHEALTHY"
    INCONCLUSIVE = "INCONCLUSIVE"


class PolicyDecision(BaseModel):
    allowed: bool
    reasons: List[str] = Field(default_factory=list)


class HealthAssessment(BaseModel):
    verdict: HealthVerdict
    reasons: List[str] = Field(default_factory=list)

    def acceptable(self, policy: "SafetyPolicy") -> bool:
        """HEALTHY passes; INCONCLUSIVE passes only if the policy allows it."""
        if self.verdict == HealthVerdict.INCONCLUSIVE:
            return not policy.inconclusive_is_unhealthy
        return self.verdict == HealthVerdict.HEALTHY


class SafetyPolicy(BaseModel):
    max_error_rate: float = 0.05
    max_latency_increase_percent: float = 20.0
    max_handshake_failures: float = 0
    observation_window_seconds: int = 30
    require_rollback_snapshot: bool = True
    require_telemetry: bool = True
    inconclusive_is_unhealthy: bool = True

    @classmethod
    def load(cls, path: Optional[str] = None) -> "SafetyPolicy":
        path = path or settings.SAFETY_POLICY_PATH
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                return cls(**(yaml.safe_load(fh) or {}))
        return cls()

    def check_preconditions(
        self,
        compatibility_ok: bool,
        compatibility_blockers: List[str],
        snapshot_available: bool,
        telemetry_available: bool,
        executor_ok: bool,
        executor_reasons: List[str],
    ) -> PolicyDecision:
        reasons: List[str] = []
        if not compatibility_ok:
            reasons.extend(compatibility_blockers or ["Compatibility Engine rejected the step."])
        if not executor_ok:
            reasons.extend(executor_reasons or ["Executor is not available."])
        if self.require_rollback_snapshot and not snapshot_available:
            reasons.append("No rollback snapshot could be captured; policy forbids changes that cannot be undone.")
        if self.require_telemetry and not telemetry_available:
            reasons.append("Telemetry is unavailable; policy forbids changes that cannot be observed.")
        return PolicyDecision(allowed=not reasons, reasons=reasons)

    def assess(self, baseline: Optional[TelemetrySample], observed: TelemetrySample) -> HealthAssessment:
        reasons: List[str] = []
        if observed.requests <= 0:
            return HealthAssessment(
                verdict=HealthVerdict.INCONCLUSIVE,
                reasons=["No traffic observed in the window, so health cannot be confirmed."],
            )

        base_hs = baseline.handshake_failures if baseline else 0.0
        if observed.handshake_failures - base_hs > self.max_handshake_failures:
            reasons.append(
                f"TLS handshake failures rose to {observed.handshake_failures:.0f} "
                f"(baseline {base_hs:.0f}, allowed increase {self.max_handshake_failures:.0f})."
            )
        err = observed.error_rate or 0.0
        if err > self.max_error_rate:
            reasons.append(f"Error rate {err:.1%} exceeds the limit of {self.max_error_rate:.1%}.")
        if baseline and baseline.p95_latency_ms and observed.p95_latency_ms:
            increase = (observed.p95_latency_ms - baseline.p95_latency_ms) / baseline.p95_latency_ms * 100
            if increase > self.max_latency_increase_percent:
                reasons.append(
                    f"p95 latency grew {increase:.0f}% ({baseline.p95_latency_ms:.0f} ms -> "
                    f"{observed.p95_latency_ms:.0f} ms), limit {self.max_latency_increase_percent:.0f}%."
                )
        if reasons:
            return HealthAssessment(verdict=HealthVerdict.UNHEALTHY, reasons=reasons)
        return HealthAssessment(
            verdict=HealthVerdict.HEALTHY,
            reasons=[f"Error rate {err:.1%}, no new handshake failures, latency within limits."],
        )
