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


def transition_run(run, to_state: str, *, reason: str | None = None, key: str | None = None) -> str:
    """Transition the run, compare-and-set against the authoritative seq.

    F-R14/§10: the from-state check and the append must be one atomic
    decision. The stream's own CAS (expected_version) closes the window: if a
    concurrent writer committed first, the stale transition is refused with
    VersionConflict rather than producing a divergent dual transition.
    """
    from .events import VersionConflict, expected_version as _expected_version

    stream = run_stream(run)
    idempotency_key = key or f"state:{run.manifest['run_id']}:{to_state}"
    for attempt in (1, 2):
        from_state = canonical_state(run)
        state.validate_run_transition(from_state, to_state)
        version = _expected_version(stream) if stream.exists() else 0
        try:
            append_run_event(
                run,
                "RUN_STATE_CHANGED",
                {"from": from_state, "to": to_state, "reason": reason},
                key=idempotency_key,
                visibility="public",
                expected_version=version,
            )
            break
        except VersionConflict:
            if attempt == 2:
                raise
            # A concurrent appender won the CAS: re-derive the state and
            # re-validate from the NEW authoritative state (never retry blindly).
            continue
    run.manifest["run_state"] = to_state
    # R01: the compatibility view follows the authoritative write — both
    # fields move together, so public_status never reports a stale state.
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
    from_state = canonical_state(run)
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
            key=f"ingest-frozen:{run.manifest['run_id']}",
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
        key=f"input-frozen:{run.manifest['run_id']}",
    )
    append_run_event(
        run,
        "RUN_STATE_CHANGED",
        {"from": from_state, "to": "INPUT_FROZEN", "reason": "input_frozen"},
        key=f"state:{run.manifest['run_id']}:INPUT_FROZEN",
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
    if canonical_state(run) != from_expected:
        return False
    transition_run(run, to_state, reason=reason)
    return True
