"""Attempt lifecycle + external intents (ADR-002). PoC for G1.

An intent without a result is unknown forever until evidence: never
auto-resend, never release unknown budget. Attempt terminals are immutable;
replay creates a new attempt with retry_of reference.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from .events import append


def record_intent(
    run_stream: Path,
    *,
    operation_id: str | None = None,
    operation_kind: str,
    target: str,
    attempt: str,
    request_hash: str,
) -> dict:
    operation_id = operation_id or uuid.uuid4().hex
    record = append(
        run_stream,
        "EXTERNAL_INTENT",
        {
            "operation_id": operation_id,
            "kind": operation_kind,
            "target": target,
            "attempt": attempt,
            "request_hash": request_hash,
        },
        idempotency_key=f"intent:{operation_id}",
    )
    return {"operation_id": operation_id, "seq": record.seq, "recorded": True}


def record_result(run_stream: Path, operation_id: str, *, observed: dict | None, status: str) -> dict:
    record = append(
        run_stream,
        "EXTERNAL_RESULT",
        {
            "operation_id": operation_id,
            "status": status,
            "observed": observed or {},
        },
        idempotency_key=f"result:{operation_id}",
    )
    return {"operation_id": operation_id, "seq": record.seq, "status": status}


def intent_outcome(run_stream: Path, operation_id: str) -> dict:
    """Intent with no committed result = unknown/INTERRUPTED; never auto-resend."""
    from .events import replay

    status = None
    for record in reversed(replay(run_stream)):
        if record.event["kind"] == "EXTERNAL_RESULT" and record.payload["operation_id"] == operation_id:
            status = record.payload["status"]
            break
    if status is None:
        return {
            "operation_id": operation_id,
            "known": False,
            "run_state": "INTERRUPTED_UNKNOWN",
            "action": "do_not_resend",
        }
    return {"operation_id": operation_id, "known": True, "status": status}
