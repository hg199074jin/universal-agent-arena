"""Core data contracts for Adaptive Model Cascade."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


class CascadeStatus(str, Enum):
    PASS = "PASS"
    PARTIAL = "PARTIAL"
    RETRYABLE = "RETRYABLE"
    ESCALATE = "ESCALATE"
    BLOCKED = "BLOCKED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"
    FAILED = "FAILED"


class FailureType(str, Enum):
    NONE = ""
    MODEL_ERROR = "MODEL_ERROR"
    RATE_LIMIT = "RATE_LIMIT"
    QUALITY_FAIL = "QUALITY_FAIL"
    VERIFIER_ERROR = "VERIFIER_ERROR"
    FIXTURE_ERROR = "FIXTURE_ERROR"
    ISOLATION_ERROR = "ISOLATION_ERROR"
    BLOCKED = "BLOCKED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    NEEDS_APPROVAL = "NEEDS_APPROVAL"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ModelCandidate:
    model_id: str
    tier: str  # C0, C1, C2, C3, TEXT
    base_model_family: str  # e.g. "deepseek-v4.1-flash", "glm-5.3-flash"
    effort: str = "standard"  # none, low, medium, high, max, standard
    effort_verified: bool = False
    cost_per_call_units: float = 0.0  # Legacy hint used ONLY as conservative fallback reserve, never billed as actual
    cost_basis: str = "unknown"  # "official_free" | "subscription" | "estimated" | "paid" | "unknown"
    provider_unit: str = "unknown"  # "workbuddy_credits" | "zhipu_5h_pct" | "qwenwork_credits" | "usd" | "unknown"
    account_window: str = "default"  # e.g. "credits", "5h", "month", "default"
    conservative_reserve_units: float | None = None
    supports_tools: bool = True
    approved_for_sensitive_audit: bool = False
    free_until: str | None = None  # ISO date/datetime e.g. "2026-12-15T00:00:00+08:00"
    requires_explicit_approval: bool = False
    quota_remaining_pct: float = 100.0
    enabled: bool = True


@dataclass
class HandoffPacket:
    """Structured partial-progress handoff between cascade attempts."""

    verified_artifacts: list[dict[str, Any]] = field(default_factory=list)
    unverified_artifacts: list[dict[str, Any]] = field(default_factory=list)
    remaining_work: list[str] = field(default_factory=list)
    artifact_hashes: dict[str, str] = field(default_factory=dict)
    prior_test_results: dict[str, Any] = field(default_factory=dict)
    last_failure_type: str = ""
    last_failure_reason: str = ""
    instruction_for_higher_tier: str = (
        "Preserve verified_artifacts unchanged. Re-inspect and fix unverified_artifacts and remaining_work."
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> HandoffPacket:
        if not isinstance(data, dict):
            return cls()
        return cls(
            verified_artifacts=list(data.get("verified_artifacts") or []),
            unverified_artifacts=list(data.get("unverified_artifacts") or []),
            remaining_work=list(data.get("remaining_work") or []),
            artifact_hashes=dict(data.get("artifact_hashes") or {}),
            prior_test_results=dict(data.get("prior_test_results") or {}),
            last_failure_type=str(data.get("last_failure_type") or ""),
            last_failure_reason=str(data.get("last_failure_reason") or ""),
            instruction_for_higher_tier=str(
                data.get("instruction_for_higher_tier")
                or "Preserve verified_artifacts unchanged. Re-inspect and fix unverified_artifacts and remaining_work."
            ),
        )


@dataclass
class WorkerOutcome:
    http_status: int
    raw_text: str = ""
    self_reported_status: str = ""
    tool_calls_count: int = 0
    files_changed: list[str] = field(default_factory=list)
    elapsed_ms: int = 0
    usage: dict[str, Any] = field(default_factory=dict)
    usage_classification: str = "unknown"  # actual | estimated | unknown
    native_quota_units: dict[str, Any] = field(default_factory=dict)
    cost_units: float | None = None
    usage_measurement: dict[str, Any] = field(default_factory=dict)
    error_code: str = ""
    failure_type: FailureType = FailureType.NONE
    missing_prerequisite: str = ""
    crashed: bool = False


@dataclass
class VerificationResult:
    passed: bool
    status: CascadeStatus
    failure_type: FailureType = FailureType.NONE
    completed_work: list[str] = field(default_factory=list)
    remaining_work: list[str] = field(default_factory=list)
    verified_artifacts: list[dict[str, Any]] = field(default_factory=list)
    unverified_artifacts: list[dict[str, Any]] = field(default_factory=list)
    artifact_hashes: dict[str, str] = field(default_factory=dict)
    test_results: dict[str, Any] = field(default_factory=dict)
    failure_reason: str = ""


@dataclass
class AttemptRecord:
    """Mandatory 15-field contract + typed diagnostics and persisted state decision."""

    task_id: str
    attempt_id: str
    tier: str
    model: str
    input_task: str
    acceptance_criteria: list[str]
    completed_work: list[str]
    remaining_work: list[str]
    artifact_paths: list[str]
    test_results: dict[str, Any]
    failure_reason: str
    next_step: str
    elapsed_ms: int
    usage: dict[str, Any]
    cost_or_quota: dict[str, Any]
    status: str
    failure_type: str = ""
    base_model_family: str = ""
    effort: str = "standard"
    tool_calls_count: int = 0
    files_changed: list[str] = field(default_factory=list)
    usage_classification: str = "unknown"
    usage_measurement: dict[str, Any] = field(default_factory=dict)
    next_decision: dict[str, Any] = field(default_factory=dict)
    task_fingerprint: str = ""
    verifier_version: str = ""
    cumulative_elapsed_ms: int = 0
    ledger_seq: int = 0
    timestamp: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CascadeTask:
    task_id: str
    prompt: str
    acceptance_criteria: list[str]
    workspace_dir: str
    state_dir: str
    sensitive_audit: bool = False
    data_classification: str = "unclassified"  # "unclassified" | "restricted" | "synthetic" | "public"
    requires_tools: bool = True
    max_budget_units: float = 2.0
    per_request_timeout_s: float = 120.0
    task_timeout_s: float = 300.0
    max_attempts: int = 8
    max_tier: str = "C2"
    approval_token: str | None = None
    allowed_tiers: tuple[str, ...] = ("C0", "C1", "C2", "C3")
    budget_policy: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
