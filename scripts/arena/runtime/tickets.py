"""Phase R follow-up F-R05a / S11 / RC01: authoritative external-call tickets.

The rule (10 §2): a real external call must never be able to consume budget
without a durable INTENT, and must never be silently re-sent after an unknown
outcome. RC01 closes the remaining holes:

* one OS-lock transaction reads+recovers the stream, validates the frozen
  budget plan, checks the operation_id and appends the EXTERNAL_INTENT — the
  reservation and the intent are the SAME durable fact;
* a replayed operation_id is never sent, even when it has no result yet
  (unknown outcome keeps the reservation; it is not a licence to retry);
* settlement verifies the original intent and appends exactly one result;
* the ledger is a derived cache, refreshed from the event projection.

The request is sent only after the lock is released and the intent is durable.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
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
    call_timeout_seconds: float = 120.0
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
            "call_timeout_seconds": self.call_timeout_seconds,
            "config_fingerprint": self.config_fingerprint,
            "authorized_scope_ref": self.authorized_scope_ref,
        }


def request_sha256(payload: Any) -> str:
    """Stable hash of the exact request we are about to make."""
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _find_intent(records: list[Any], operation_id: str) -> Any | None:
    for record in records:
        event = record.event
        if event.get("kind") != "EXTERNAL_INTENT":
            continue
        payload = event.get("payload") or {}
        if payload.get("operation_id") == operation_id:
            return record
    return None


def _find_result(records: list[Any], operation_id: str) -> dict | None:
    for record in records:
        event = record.event
        if event.get("kind") != "EXTERNAL_RESULT":
            continue
        payload = event.get("payload") or {}
        if payload.get("operation_id") == operation_id:
            return payload
    return None


def remaining_wall_seconds(ticket: ExternalTicket, *, now: float | None = None) -> float:
    """Seconds until the FROZEN run deadline (0 if already passed)."""
    value = ticket.deadline_utc
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return 0.0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    current = now if now is not None else _now_utc().timestamp()
    return max(0.0, parsed.timestamp() - current)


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

    RC01: the whole decision is one transaction under the stream's write lock:
    read+recover, find the operation_id, project usage from events, check the
    frozen caps/deadline, append EXTERNAL_INTENT. The caller may only send after
    this returns a NEW ticket. A replay ticket (same operation_id, whether or
    not a result exists) must not be sent again.
    """
    from ..runtime import lifecycle
    from ..runtime.budget_plan import (
        BudgetPlanError,
        check_budget,
        ensure_plan_locked,
        project_usage,
    )
    from ..runtime.events import append_locked, read_recover_locked
    from ..runtime.locks import StreamWriteLock

    if ledger is None:
        raise TicketError("an external call requires a run-scoped budget ledger")
    counters = dict(counters) if counters is not None else {"logical_stage_calls": 1}
    request_hash = request_sha256(request)
    operation_id = operation_id or f"{stage}:{request_hash[:16]}"
    run_id = str(run.manifest["run_id"])
    stream = lifecycle.run_stream(run)

    with StreamWriteLock(stream):
        stream.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        view = read_recover_locked(stream, stream_id=run_id, run_id=run_id)
        plan = ensure_plan_locked(
            view,
            ledger=ledger,
            run_id=run_id,
            strategy=run.manifest.get("strategy"),
            config_fingerprint=config_fingerprint,
        )
        adopt = getattr(ledger, "adopt_plan", None)
        if adopt is not None:
            adopt(plan)
        old = _find_intent(view.records, operation_id)
        if old is not None:
            payload = old.event.get("payload") or {}
            if payload.get("request_sha256") not in (None, request_hash):
                raise TicketError(
                    f"operation {operation_id!r} already used for a different request"
                )
            result = _find_result(view.records, operation_id)
            return ExternalTicket(
                operation_id=operation_id,
                run_id=run_id,
                stage=stage,
                kind=kind,
                request_sha256=request_hash,
                reserved={},
                deadline_utc=str(payload.get("deadline_utc") or plan.get("deadline_utc")),
                config_fingerprint=config_fingerprint,
                authorized_scope_ref=authorized_scope_ref,
                call_timeout_seconds=float(payload.get("call_timeout_seconds") or timeout_seconds),
                is_replay=True,
                settled=result is not None,
                outcome=(str(result.get("status") or UNKNOWN) if result is not None else None),
            )
        usage, reached = project_usage(view.records, plan.get("opening_usage"))
        try:
            check_budget(plan, usage, counters)
        except BudgetPlanError as exc:
            raise TicketError(str(exc)) from exc
        ticket = ExternalTicket(
            operation_id=operation_id,
            run_id=run_id,
            stage=stage,
            kind=kind,
            request_sha256=request_hash,
            reserved=counters,
            deadline_utc=str(plan.get("deadline_utc")),
            config_fingerprint=config_fingerprint,
            authorized_scope_ref=authorized_scope_ref,
            call_timeout_seconds=float(timeout_seconds),
        )
        append_locked(
            view,
            "EXTERNAL_INTENT",
            ticket.as_intent_payload(),
            idempotency_key=f"intent:{operation_id}",
            visibility="private",
        )
        usage_after, reached_after = project_usage(view.records, plan.get("opening_usage"))

    # The event is durable; refreshing the derived cache may fail without
    # weakening the reservation (the next decision re-projects from events).
    try:
        sync = getattr(ledger, "apply_event_projection", None)
        if sync is not None:
            sync(usage_after, reached_after)
    except Exception:
        pass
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
    """Record exactly one EXTERNAL_RESULT after verifying its intent.

    Idempotent for the identical result; a second, different result for the
    same operation is refused (no double settlement).
    """
    from ..runtime import lifecycle
    from ..runtime.events import IdempotencyConflict, append_locked, read_recover_locked
    from ..runtime.locks import StreamWriteLock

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
        "usage": usage if usage is not None else {},
        "error_class": error_class,
    }
    if response is not None:
        payload["response_sha256"] = request_sha256(response)
    stream = lifecycle.run_stream(run)
    run_id = str(run.manifest["run_id"])
    with StreamWriteLock(stream):
        view = read_recover_locked(stream, stream_id=run_id, run_id=run_id)
        intent = _find_intent(view.records, ticket.operation_id)
        if intent is None:
            raise TicketError(f"no durable intent for operation {ticket.operation_id!r}")
        intent_payload = intent.event.get("payload") or {}
        if intent_payload.get("request_sha256") not in (None, ticket.request_sha256):
            raise TicketError(
                f"intent for {ticket.operation_id!r} is bound to a different request"
            )
        existing = _find_result(view.records, ticket.operation_id)
        if existing is not None:
            if existing == payload:
                ticket.settled = True
                ticket.outcome = status
                return {"seq": None, "payload": payload, "idempotent": True}
            raise IdempotencyConflict(f"result:{ticket.operation_id}", int(intent.seq))
        record = append_locked(
            view,
            "EXTERNAL_RESULT",
            payload,
            idempotency_key=f"result:{ticket.operation_id}",
            visibility="private",
        )
    ticket.settled = True
    ticket.outcome = status
    return {"seq": record.seq, "payload": payload}


def _settlement_status(stream: Path, operation_id: str) -> str | None:
    from ..runtime.events import replay

    result = _find_result(replay(stream), operation_id)
    return str(result.get("status") or UNKNOWN) if result is not None else None
