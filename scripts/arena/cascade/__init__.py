"""Adaptive Model Cascade package built atop Universal Agent Arena."""
from .controller import CascadeController, CascadeRunResult
from .executors import HttpTextExecutor, MockCascadeExecutor, OpenCodeCascadeExecutor
from .models import (
    AttemptRecord,
    CascadeStatus,
    CascadeTask,
    FailureType,
    HandoffPacket,
    ModelCandidate,
    VerificationResult,
    WorkerOutcome,
)
from .policy import EscalationPolicy, QuotaSnapshot, expand_group_members, fetch_magpie_quotas
from .storage import CascadeStore, idempotent_write_once, reconcile_state_and_ledger
from .verifier import ExternalCommandVerifier, ExternalPythonVerifier, WorkspaceVerifier

__all__ = [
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
    "expand_group_members",
    "fetch_magpie_quotas",
    "idempotent_write_once",
    "reconcile_state_and_ledger",
]
