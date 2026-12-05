"""Phase R follow-up F-R05a / S11: authoritative external-call tickets.

The rule (10 §2): a real external call must never be able to consume budget
without a durable INTENT, and must never be silently re-sent after an unknown
outcome. This module is the single place that binds a budget reservation to an
EXTERNAL_INTENT event, and settles it with exactly one EXTERNAL_RESULT.

Design in one sentence: reserve-then-intent under the ledger's OS lock, call
outside the lock, settle under the lock — with an unknown outcome keeping the
reservation (never released without proof it was not sent).

The ticket is deliberately NOT a second ledger: it charges the existing
BudgetLedger (which now re-reads under a cross-process OS lock) and appends to
the existing authoritative event stream.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

UNKNOWN = "unknown"
SETTLED_STATUSES = {"success", "known_failure", "unknown"}


class TicketError(RuntimeError):
    pass


@dataclass
class ExternalTicket:
    operation_id: str
    run_id: str
    stage: str
    kind: str
    request_sha256: str
    reserved: dict[str, int]
    deadline_utc: str
    config_fingerprint: str | None = None
    authorized_scope_ref: str | None = None
    is_replay: bool = False
    settled: bool = False
    outcome: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def as_intent_payload(self) -> dict[str, Any]:
        return {
            "operation_id": self.operation_id,
            "stage": self.stage,
            "kind": self.kind,
            "request_sha256": self.request_sha256,
            "reserved": dict(self.reserved),
            "deadline_utc": self.deadline_utc,
            "config_fingerprint": self.config_fingerprint,
            "authorized_scope_ref": self.authorized_scope_ref,
        }


def request_sha256(payload: Any) -> str:
    """Stable hash of the exact request we are about to make."""
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def reserve_external_call(
    run,
    ledger,
    *,
    stage: str,
    kind: str,
    request: Any,
    operation_id: str | None = None,
    timeout_seconds: float = 120.0,
    config_fingerprint: str | None = None,
    authorized_scope_ref: str | None = None,
    counters: dict[str, int] | None = None,
) -> ExternalTicket:
    """Atomically reserve budget AND record the durable intent BEFORE the call.

    Order matters and is the whole point (RED at b78a032: intent was recorded
    after the request, and budget was charged at finalization, so a crash could
    consume quota with no evidence and vice versa):

      1. reserve the caller-declared counters on the shared ledger (cross-process
         safe, re-reads under an OS lock) — this is the authoritative budget;
      2. append EXTERNAL_INTENT with the same operation_id and request hash.

    Callers declare the exact counters for the request: the Deep adapter passes
    ``api_requests`` for every HTTP request (including tool rounds) and adds
    ``logical_stage_calls`` only when it owns the logical charge; the Deep
    orchestrator passes no logical counter because it already charged the role.
    A tool continuation therefore never double-charges the logical task.

    If step 2 fails, the reservation is released only when we can prove the
    request was never sent (it never was — we have not left this function), so
    this is the one safe release case. Any later failure keeps the reservation.
    """
    from ..runtime import lifecycle
    from ..runtime.events import replay
    from ..review.budget import BudgetError

    counters = dict(counters) if counters is not None else {"logical_stage_calls": 1}
    request_hash = request_sha256(request)
    operation_id = operation_id or f"{stage}:{request_hash[:16]}"
    deadline = (_now_utc() + timedelta(seconds=float(timeout_seconds))).isoformat()

    # Replay detection BEFORE reserving: an intent with this operation_id means
    # the call may already have happened — never reserve twice, never resend.
    stream = lifecycle.run_stream(run)
    if stream.exists():
        for record in replay(stream):
            if record.event.get("kind") != "EXTERNAL_INTENT":
                continue
            payload = record.event.get("payload") or {}
            if payload.get("operation_id") != operation_id:
                continue
            if payload.get("request_sha256") not in (None, request_hash):
                raise TicketError(
                    f"operation {operation_id!r} already used for a different request"
                )
            settled = _settlement_status(stream, operation_id)
            return ExternalTicket(
                operation_id=operation_id,
                run_id=run.manifest["run_id"],
                stage=stage,
                kind=kind,
                request_sha256=request_hash,
                reserved={},
                deadline_utc=str(payload.get("deadline_utc") or deadline),
                is_replay=True,
                settled=settled is not None,
                outcome=settled,
            )

    try:
        if counters:
            ledger.record(**counters)
    except BudgetError:
        raise

    ticket = ExternalTicket(
        operation_id=operation_id,
        run_id=run.manifest["run_id"],
        stage=stage,
        kind=kind,
        request_sha256=request_hash,
        reserved=counters,
        deadline_utc=deadline,
        config_fingerprint=config_fingerprint,
        authorized_scope_ref=authorized_scope_ref,
    )
    try:
        lifecycle.append_run_event(
            run,
            "EXTERNAL_INTENT",
            ticket.as_intent_payload(),
            key=f"intent:{operation_id}",
        )
    except Exception:
        # The request was never sent (we are still inside the reserve helper),
        # so releasing the reservation is provably safe.
        _release_quietly(ledger, counters)
        raise
    return ticket


def settle_external_call(
    run,
    ticket: ExternalTicket,
    *,
    status: str,
    usage: dict[str, Any] | None = None,
    response_artifact_hash: str | None = None,
    observed_model: str | None = None,
    error_class: str | None = None,
    response: Any = None,
) -> dict[str, Any]:
    """Record exactly one EXTERNAL_RESULT. Unknown keeps the reservation.

    ``status`` must be success / known_failure / unknown. A business-level
    rejection of a successfully-transported response is NOT the same thing as a
    transport failure — callers pass ``status`` accordingly and the event keeps
    both facts.
    """
    from ..runtime import lifecycle

    if status not in SETTLED_STATUSES:
        raise TicketError(f"status must be one of {sorted(SETTLED_STATUSES)}, got {status!r}")
    if ticket.settled:
        raise TicketError(f"operation {ticket.operation_id!r} is already settled")
    payload = {
        "operation_id": ticket.operation_id,
        "request_sha256": ticket.request_sha256,
        "status": status,
        "response_artifact_hash": response_artifact_hash,
        "observed_model": observed_model,
        "usage": usage or {},
        "error_class": error_class,
    }
    if response is not None:
        payload["response_sha256"] = request_sha256(response)
    record = lifecycle.append_run_event(
        run,
        "EXTERNAL_RESULT",
        payload,
        key=f"result:{ticket.operation_id}",
    )
    ticket.settled = True
    ticket.outcome = status
    return {"seq": record.seq, "payload": payload}


def _settlement_status(stream: Path, operation_id: str) -> str | None:
    from ..runtime.events import replay

    for record in replay(stream):
        if record.event.get("kind") != "EXTERNAL_RESULT":
            continue
        payload = record.event.get("payload") or {}
        if payload.get("operation_id") == operation_id:
            return str(payload.get("status") or UNKNOWN)
    return None


def _release_quietly(ledger, counters: dict[str, int]) -> None:
    """Undo a reservation we can PROVE was never used (request never sent)."""
    release = getattr(ledger, "release", None)
    if release is None:
        return
    try:
        release(**counters)
    except Exception:
        return
