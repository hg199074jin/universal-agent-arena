"""Run lifecycle glue: authoritative events + derived compatibility files.

The append-only stream is the truth (ADR-001); manifest.json/public-status.json
remain derived compatibility outputs written after each durable event.
"""
from __future__ import annotations

from pathlib import Path

from . import state
from .events import append


def run_stream(run) -> Path:
    return run.run_dir / "events.jsonl"


class StateConflict(RuntimeError):
    """The authoritative state no longer matches the caller's expected state."""


def append_run_event(run, kind: str, payload: dict, *, key: str | None = None, visibility: str = "private", slot: str | None = None, attempt_id: str | None = None, expected_version: int | None = None):
    return append(
        run_stream(run),
        kind,
        payload,
        idempotency_key=key,
        stream_id=run.manifest["run_id"],
        run_id=run.manifest["run_id"],
        visibility=visibility,
        public_slot=slot,
        attempt_id=attempt_id,
        expected_version=expected_version,
    )


def canonical_state(run) -> str:
    """R01: derive run state from the authoritative event stream.

    - events.jsonl present: RUN_CREATED -> CREATED; RUN_STATE_CHANGED.to wins;
      a corrupt chain raises CorruptStream (fail-closed, never trusts manifest).
    - legacy runs without an event stream fall back to the manifest compatibility
      view (old runs are not retro-fabricated).
    """
    stream = run.run_dir / "events.jsonl"
    if not stream.exists():
        return run.manifest.get("run_state") or "CREATED"
    from .events import replay

    derived = None
    for record in replay(stream):
        kind = record.event.get("kind")
        if kind == "RUN_CREATED":
            derived = "CREATED"
        elif kind == "RUN_STATE_CHANGED":
            target = (record.event.get("payload") or {}).get("to")
            if target:
                derived = target
    return derived or (run.manifest.get("run_state") or "CREATED")


def transition_run(run, to_state: str, *, reason: str | None = None, key: str | None = None,
                   from_expected: str | None = None) -> str:
    """Transition the run atomically against the authoritative stream.

    RC03/B1: state derivation, edge validation, idempotency and append happen
    inside ONE StreamWriteLock transaction. The old read-state/read-seq/write
    sequence could validate an edge against state at seq N while CAS-ing at
    seq M, letting a concurrent writer slip a transition in between.
    """
    from .events import append_locked, read_recover_locked
    from .locks import StreamWriteLock

    stream = run_stream(run)
    idempotency_key = key or f"state:{run.manifest['run_id']}:{to_state}"
    if stream.exists():
        with StreamWriteLock(stream):
            view = read_recover_locked(stream, stream_id=run.manifest["run_id"],
                                       run_id=run.manifest["run_id"])
            from_state = None
            for record in view.records:
                kind = record.event.get("kind")
                if kind == "RUN_CREATED":
                    from_state = "CREATED"
                elif kind == "RUN_STATE_CHANGED":
                    target = (record.event.get("payload") or {}).get("to")
                    if target:
                        from_state = target
            if from_state is None:
                from_state = run.manifest.get("run_state") or "CREATED"
            if from_expected is not None and from_state != from_expected:
                raise StateConflict(
                    f"state is {from_state!r}, not the expected {from_expected!r}"
                )
            state.validate_run_transition(from_state, to_state)
            record = append_locked(
                view,
                "RUN_STATE_CHANGED",
                {"from": from_state, "to": to_state, "reason": reason},
                idempotency_key=idempotency_key,
                visibility="public",
            )
    else:
        # Legacy run without an event stream: the manifest is the only view.
        # CR-026: a mismatched from_expected is a real conflict — silently
        # returning the current state hid races from callers that use
        # from_expected as a guard.
        from_state = run.manifest.get("run_state") or "CREATED"
        if from_expected is not None and from_state != from_expected:
            raise StateConflict(
                f"state is {from_state!r}, not the expected {from_expected!r}"
            )
        state.validate_run_transition(from_state, to_state)
        record = None
    run.manifest["run_state"] = to_state
    run.manifest["state"] = to_state
    run.save_manifest()
    run.save_public_status()
    return to_state


def create_initial_event(run, *, task_sha256: str, workspace_type: str, race_type: str, requested_workers: int) -> None:
    create_key = run.manifest["create_key"]
    append_run_event(
        run,
        "RUN_CREATED",
        {
            "task_hash": task_sha256,
            "workspace_type": workspace_type,
            "race_type": race_type,
            "requested_workers": requested_workers,
            "create_key": create_key,
            "request_hash": task_sha256,
        },
        key=create_key,
    )
    run.manifest["run_state"] = "CREATED"
    run.save_manifest()
    run.save_public_status()


def freeze_inputs(run, *, task_sha256: str, input_manifest_ref: str = "input-manifest.json", acceptance_hash: str | None = None, evidence_snapshot_hash: str | None = None) -> None:
    # CR-026: the state read, edge validation and all three event appends are
    # ONE StreamWriteLock transaction. The old read-validate-then-append
    # sequence let a concurrent writer move the run between the validation
    # and the INPUT_FROZEN append, freezing a run that had already left
    # CREATED (or double-appending the state change against a different
    # from-state).
    from .events import append_locked, read_recover_locked
    from .locks import StreamWriteLock

    stream = run_stream(run)
    run_id = run.manifest["run_id"]
    if stream.exists():
        with StreamWriteLock(stream):
            view = read_recover_locked(stream, stream_id=run_id, run_id=run_id)
            from_state = None
            for record in view.records:
                kind = record.event.get("kind")
                if kind == "RUN_CREATED":
                    from_state = "CREATED"
                elif kind == "RUN_STATE_CHANGED":
                    target = (record.event.get("payload") or {}).get("to")
                    if target:
                        from_state = target
            if from_state is None:
                from_state = run.manifest.get("run_state") or "CREATED"
            state.validate_run_transition(from_state, "INPUT_FROZEN")
            if evidence_snapshot_hash:
                append_locked(
                    view,
                    "INGEST_FROZEN",
                    {
                        "input_snapshot_id": run.manifest.get("evidence", {}).get("input_snapshot_id"),
                        "snapshot_hash": evidence_snapshot_hash,
                        "extractor_version": run.manifest.get("evidence", {}).get("extractor_version"),
                        "file_count": run.manifest.get("evidence", {}).get("file_count"),
                        "anchor_count": run.manifest.get("evidence", {}).get("anchor_count"),
                    },
                    idempotency_key=f"ingest-frozen:{run_id}",
                    visibility="public",
                )
            append_locked(
                view,
                "INPUT_FROZEN",
                {
                    "input_manifest_ref": input_manifest_ref,
                    "task_hash": task_sha256,
                    "baseline_acceptance_hash": acceptance_hash,
                    "workspace_type": run.manifest.get("workspace_type"),
                    "evidence_snapshot_hash": evidence_snapshot_hash,
                },
                idempotency_key=f"input-frozen:{run_id}",
            )
            append_locked(
                view,
                "RUN_STATE_CHANGED",
                {"from": from_state, "to": "INPUT_FROZEN", "reason": "input_frozen"},
                idempotency_key=f"state:{run_id}:INPUT_FROZEN",
                visibility="public",
            )
    else:
        # Legacy run without an event stream: the manifest is the only view.
        from_state = run.manifest.get("run_state") or "CREATED"
        state.validate_run_transition(from_state, "INPUT_FROZEN")
        if evidence_snapshot_hash:
            append_run_event(
                run,
                "INGEST_FROZEN",
                {
                    "input_snapshot_id": run.manifest.get("evidence", {}).get("input_snapshot_id"),
                    "snapshot_hash": evidence_snapshot_hash,
                    "extractor_version": run.manifest.get("evidence", {}).get("extractor_version"),
                    "file_count": run.manifest.get("evidence", {}).get("file_count"),
                    "anchor_count": run.manifest.get("evidence", {}).get("anchor_count"),
                },
                key=f"ingest-frozen:{run_id}",
                visibility="public",
            )
        append_run_event(
            run,
            "INPUT_FROZEN",
            {
                "input_manifest_ref": input_manifest_ref,
                "task_hash": task_sha256,
                "baseline_acceptance_hash": acceptance_hash,
                "workspace_type": run.manifest.get("workspace_type"),
                "evidence_snapshot_hash": evidence_snapshot_hash,
            },
            key=f"input-frozen:{run_id}",
        )
        append_run_event(
            run,
            "RUN_STATE_CHANGED",
            {"from": from_state, "to": "INPUT_FROZEN", "reason": "input_frozen"},
            key=f"state:{run_id}:INPUT_FROZEN",
            visibility="public",
        )
    run.manifest["run_state"] = "INPUT_FROZEN"
    run.save_manifest()
    run.save_public_status()


def assign_slots(run, *, config_hash: str) -> None:
    for slot, worker_id in sorted(run.slot_to_worker.items()):
        append_run_event(
            run,
            "SLOT_ASSIGNED",
            {"public_slot": slot, "private_agent_ref": worker_id, "config_hash": config_hash},
            key=f"slot:{run.manifest['run_id']}:{slot}",
            slot=slot,
        )


def has_event_stream(run) -> bool:
    return run_stream(run).exists()


def transition_if(run, from_expected: str, to_state: str, *, reason: str | None = None) -> bool:
    """Best-effort lifecycle transition for compatibility paths; never fake an edge."""
    try:
        transition_run(run, to_state, reason=reason, from_expected=from_expected)
    except StateConflict:
        return False
    return True
