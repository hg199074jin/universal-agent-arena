"""Single eligibility function (B01/T01).

Every caller (scheduler facts, runner, results/finalize) funnels through
worker_eligible. No later stage may recompute or override an upstream failure:
process failure, cleanup uncertainty, schema invalidity, integrity failure and
missing Build acceptance each veto eligibility independently.

Document tasks do not require independent acceptance; Build tasks do.
"""
from __future__ import annotations

FAILED_VERIFICATION = {"FAILED", "TIMEOUT", "INTEGRITY_FAILED", "ERROR"}


def worker_eligible(
    *,
    status: str | None,
    schema_valid: bool,
    verification_status: str | None,
    cleanup_verified: bool | None,
    integrity_ok: bool,
    workspace_type: str | None,
    postrun_verification: dict | None = None,
) -> dict:
    """Return {eligible, reasons, verification}; conservative on missing facts."""
    reasons: list[str] = []
    verification = verification_status or "NOT_VERIFIED"
    if status != "SUCCESS":
        reasons.append("PROCESS_NOT_SUCCESS")
    if cleanup_verified is not True:
        reasons.append("CLEANUP_UNCERTAIN")
    if not schema_valid:
        reasons.append("SCHEMA_INVALID")
    if not integrity_ok:
        reasons.append("INTEGRITY_FAILED")
    if verification in FAILED_VERIFICATION:
        reasons.append("VERIFICATION_FAILED")
    if workspace_type == "Build" and verification != "PASSED":
        reasons.append("BUILD_ACCEPTANCE_NOT_PASSED")
    # BA05: the isolated post-run acceptance result is authoritative too; it is
    # never masked by an earlier regular-acceptance pass.
    if postrun_verification is not None:
        postrun_status = postrun_verification.get("status")
        if postrun_status == "TIMEOUT":
            reasons.append("POSTRUN_TIMEOUT")
        elif postrun_status != "PASSED":
            reasons.append("POSTRUN_ACCEPTANCE_FAILED")
    return {"eligible": not reasons, "reasons": reasons, "verification": verification}
