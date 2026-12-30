"""C02: dynamic escalation — versioned records, never backward state jumps.

Escalation happens inside VERIFYING/JUDGING (e.g. major dispute, insufficient
coverage, deterministic failure): a NEW versioned record under
runs/<id>/escalations/v<N>/ plus manifest["escalations"] — frozen candidates
and RESULT_FROZEN are untouched; VERDICT_FROZEN or terminal refuses with
STATE_CONFLICT. Substitute/different-model changes are explicit
(substitute_not_equivalent, model_combination_diff) — never silent fallback
(C-T05/C-T06).
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ESCALATION_TRIGGERS = {"major_dispute", "insufficient_coverage", "deterministic_failure", "not_acceptance"}


class EscalationError(RuntimeError):
    pass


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
    """Versioned escalation record; refuses once the verdict is frozen.

    CR-009: ``run_id`` is a caller-supplied path segment; it is validated and
    (when the runs root is supplied) the resolved run_dir must stay inside it.
    """
    from ..storage.catalog import RegistrationError, validate_run_id

    try:
        validate_run_id(run_id)
    except RegistrationError as exc:
        raise EscalationError(str(exc)) from exc
    if trigger not in ESCALATION_TRIGGERS:
        raise EscalationError(f"unknown escalation trigger: {trigger}")
    if run_state in {"VERDICT_FROZEN", "COMPLETED", "FAILED", "CANCELLED", "INTEGRATION_REJECTED"}:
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
    existing = []
    escalations_dir = root / "escalations"
    if escalations_dir.exists():
        existing = [
            json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(escalations_dir.glob("v*/record.json"))
        ]
    version = max((int(item.get("version", 0)) for item in existing), default=0) + 1
    if budget_delta and not authorization_ref:
        raise EscalationError("budget increase requires an authorization record")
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
    (target / "record.json").write_text(json.dumps(record, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    _emit_escalated(run_dir, record)
    _persist_manifest_summary(Path(run_dir) / "manifest.json", record)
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
            tmp_path = manifest_path.with_name(manifest_path.name + ".tmp")
            with tmp_path.open("w", encoding="utf-8") as handle:
                json.dump(manifest, handle, indent=2, sort_keys=True, ensure_ascii=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            tmp_path.chmod(0o600)
            tmp_path.replace(manifest_path)
    except (OSError, json.JSONDecodeError):
        pass  # the versioned record under escalations/ is the source of truth


def _emit_escalated(run_dir: Path, record: dict[str, Any]) -> None:
    from ..runtime.events import append as append_event

    append_event(
        Path(run_dir) / "events.jsonl",
        "RUN_ESCALATED",
        {
            "version": record["version"],
            "trigger": record["trigger"],
            "reason": str(record["reason"])[:200],
        },
        idempotency_key=f"escalate:{record['run_id']}:v{record['version']}",
        stream_id=record["run_id"],
        run_id=record["run_id"],
    )


def is_authorized_continuation(record: dict[str, Any]) -> bool:
    """A continuation past strategy budgets needs an explicit authorization."""
    return bool(record.get("authorization_ref"))
