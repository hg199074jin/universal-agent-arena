"""Adaptive Model Cascade package built atop Universal Agent Arena."""
from .controller import CascadeController, CascadeRunResult
from .executors import HttpTextExecutor, MockCascadeExecutor, OpenCodeCascadeExecutor, build_sanitized_subprocess_env
from .models import (
    ApprovalGrant,
    AttemptRecord,
    CascadeStatus,
    CascadeTask,
    FailureType,
    HandoffPacket,
    ModelCandidate,
    VerificationResult,
    WorkerOutcome,
)
from .policy import EscalationPolicy, QuotaSnapshot, check_expiry_and_protected, expand_group_members, fetch_magpie_quotas
from .storage import CascadeStore, idempotent_write_once, reconcile_state_and_ledger
from .verifier import ExternalCommandVerifier, ExternalPythonVerifier, WorkspaceVerifier, validate_verification_result

__all__ = [
    "ApprovalGrant",
    "AttemptRecord",
    "CascadeController",
    "CascadeRunResult",
    "CascadeStatus",
    "CascadeStore",
    "CascadeTask",
    "EscalationPolicy",
    "ExternalCommandVerifier",
    "ExternalPythonVerifier",
    "FailureType",
    "HandoffPacket",
    "HttpTextExecutor",
    "MockCascadeExecutor",
    "ModelCandidate",
    "OpenCodeCascadeExecutor",
    "QuotaSnapshot",
    "VerificationResult",
    "WorkerOutcome",
    "WorkspaceVerifier",
    "build_sanitized_subprocess_env",
    "check_expiry_and_protected",
    "expand_group_members",
    "fetch_magpie_quotas",
    "idempotent_write_once",
    "reconcile_state_and_ledger",
    "validate_verification_result",
]
