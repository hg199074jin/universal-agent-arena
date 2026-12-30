"""C02: dynamic escalation — versioned records, never backward state jumps.

Escalation happens inside VERIFYING/JUDGING (e.g. major dispute, insufficient
coverage, deterministic failure): a NEW versioned record under
runs/<id>/escalations/v<N>/ plus manifest["escalations"] — frozen candidates
and RESULT_FROZEN are untouched; terminal states (COMPLETED, BLOCKED, FAILED,
CANCELLED, INTERRUPTED), VERDICT_FROZEN and INTEGRATION_REJECTED refuse.
Substitute/different-model changes are explicit (substitute_not_equivalent,
model_combination_diff) — never silent fallback (C-T05/C-T06).

CR-022: the whole mutation happens inside ONE StreamWriteLock transaction over
the run's event stream — the canonical state is derived from the stream (a
stale or absent manifest cannot smuggle an escalation past a terminal run),
the next version is allocated from committed RUN_ESCALATED events, the record
is written through a unique temp file + os.replace, and RUN_ESCALATED is
appended on the same locked view. Two concurrent escalations therefore get
distinct v1/v2 records that match events.jsonl.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..runtime.state import RUN_TERMINAL

ESCALATION_TRIGGERS = {"major_dispute", "insufficient_coverage", "deterministic_failure", "not_acceptance"}
#: CR-022: every terminal run state (BLOCKED and INTERRUPTED included) plus the
#: frozen-verdict / rejected-integration states refuse an escalation.
ESCALATION_REFUSED_STATES = RUN_TERMINAL | {"VERDICT_FROZEN", "INTEGRATION_REJECTED"}


class EscalationError(RuntimeError):
    pass


def _canonical_state(records: list[Any]) -> str | None:
    """CR-022: derive the run state from the authoritative event stream.

    RUN_CREATED -> CREATED; the last RUN_STATE_CHANGED payload["to"] wins.
    ``None`` when the stream carries no run-state events (legacy runs).
    """
    derived = None
    for record in records:
        kind = record.event.get("kind")
        if kind == "RUN_CREATED":
            derived = "CREATED"
        elif kind == "RUN_STATE_CHANGED":
            target = (record.event.get("payload") or {}).get("to")
            if target:
                derived = target
    return derived


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    """CR-022: unique temp name + fsync + os.replace — two concurrent writers
    never collide on a shared ``record.json.tmp``."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        tmp.chmod(0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def record_escalation(
    run_dir: Path,
    *,
    run_id: str,
    reason: str,
    trigger: str,
    budget_delta: dict[str, Any] | None = None,
    authorization_ref: str | None = None,
    model_combination_diff: dict[str, Any] | None = None,
    substitute_not_equivalent: bool = False,
    run_state: str | None = None,
    runs_root: Path | None = None,
) -> dict[str, Any]:
    """Versioned escalation record; refuses once the run is terminal/frozen.

    ``run_state`` is the caller's (possibly stale) manifest view and is only a
    secondary check: the canonical state comes from the event stream under the
    write lock, so passing ``None`` or a stale non-terminal value cannot bypass
    a terminal run (CR-009 keeps the path-scope validation).
    """
    from ..runtime.events import EventStreamError, append_locked, read_recover_locked
    from ..runtime.locks import StreamWriteLock
    from ..storage.catalog import RegistrationError, validate_run_id

    try:
        validate_run_id(run_id)
    except RegistrationError as exc:
        raise EscalationError(str(exc)) from exc
    if trigger not in ESCALATION_TRIGGERS:
        raise EscalationError(f"unknown escalation trigger: {trigger}")
    if run_state in ESCALATION_REFUSED_STATES:
        raise EscalationError(f"escalation refused: run state {run_state} is terminal")
    root = Path(run_dir)
    if runs_root is not None:
        resolved_root = Path(runs_root).resolve()
        if not root.resolve().is_relative_to(resolved_root):
            raise EscalationError(f"run directory escapes the runs root: {run_id!r}")
        if root.name != run_id:
            raise EscalationError(
                f"run directory does not match run_id: {root.name!r} != {run_id!r}"
            )
    if budget_delta and not authorization_ref:
        raise EscalationError("budget increase requires an authorization record")

    stream = root / "events.jsonl"
    try:
        with StreamWriteLock(stream):
            view = read_recover_locked(stream, stream_id=run_id, run_id=run_id)
            # CR-022: canonical state from the stream wins over the caller's
            # manifest view; terminal states refuse even when the caller passed
            # None or a stale non-terminal value (fail closed).
            canonical = _canonical_state(view.records)
            for state in (canonical, run_state):
                if state is not None and state in ESCALATION_REFUSED_STATES:
                    raise EscalationError(f"escalation refused: run state {state} is terminal")
            # Version allocation happens INSIDE the lock: committed RUN_ESCALATED
            # events are authoritative; legacy record.json dirs are the fallback
            # for runs whose escalations predate the stream.
            stream_versions = [
                int((record.event.get("payload") or {}).get("version") or 0)
                for record in view.records
                if record.event.get("kind") == "RUN_ESCALATED"
            ]
            escalations_dir = root / "escalations"
            disk_versions = (
                [
                    int(json.loads(path.read_text(encoding="utf-8")).get("version", 0))
                    for path in sorted(escalations_dir.glob("v*/record.json"))
                ]
                if escalations_dir.exists()
                else []
            )
            version = max(stream_versions + disk_versions, default=0) + 1
            record = {
                "version": version,
                "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "run_id": run_id,
                "trigger": trigger,
                "reason": reason,
                "budget_delta": budget_delta or {},
                "authorization_ref": authorization_ref,
                "model_combination_diff": model_combination_diff or {},
                "substitute_not_equivalent": substitute_not_equivalent,
            }
            target = escalations_dir / f"v{version}"
            target.mkdir(parents=True, exist_ok=True, mode=0o700)
            _atomic_write(target / "record.json", record)
            append_locked(
                view,
                "RUN_ESCALATED",
                {
                    "version": record["version"],
                    "trigger": record["trigger"],
                    "reason": str(record["reason"])[:200],
                },
                idempotency_key=f"escalate:{run_id}:v{version}",
            )
            _persist_manifest_summary(root / "manifest.json", record)
    except EventStreamError as exc:
        raise EscalationError(f"event stream rejected the escalation: {exc}") from exc
    return record


def _persist_manifest_summary(manifest_path: Path, record: dict[str, Any]) -> None:
    """manifest['escalations'] grows append-only (frozen candidates untouched)."""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(manifest, dict):
            escalations = manifest.setdefault("escalations", [])
            escalations.append(
                {
                    "version": record["version"],
                    "trigger": record["trigger"],
                    "reason": str(record["reason"])[:200],
                }
            )
            # Atomic manifest write: readers never observe a half-written file.
            # CR-022: unique temp name — a fixed manifest.json.tmp could be
            # clobbered by two concurrent escalations.
            tmp_path = manifest_path.with_name(
                f"{manifest_path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp"
            )
            with tmp_path.open("w", encoding="utf-8") as handle:
                json.dump(manifest, handle, indent=2, sort_keys=True, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            tmp_path.chmod(0o600)
            tmp_path.replace(manifest_path)
    except (OSError, json.JSONDecodeError):
        pass  # the versioned record under escalations/ is the source of truth


def is_authorized_continuation(record: dict[str, Any]) -> bool:
    """A continuation past strategy budgets needs an explicit authorization."""
    return bool(record.get("authorization_ref"))
