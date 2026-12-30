"""Recovery and leftover scanning (R15/T11/T13).

Unregistered run directories are never scheduled; tombstones exclude from
discovery; a torn tail is backed up and truncated only via explicit recovery.
"""
from __future__ import annotations

from pathlib import Path

from ..storage.catalog import catalog_path, discover_runs
from .events import CorruptStream, EventStreamError, replay, recover
from . import lease as lease_module
from ..process import pid_start_token


def scan_leftovers(runs_root: Path, *, now: float | None = None, stale_after: float | None = None) -> dict:
    """Read-only leftover scan for `doctor --scan-leftovers` (GA-007/T05).

    Reports unregistered runs, attempt lease health, and unknown intents
    (EXTERNAL_INTENT without EXTERNAL_RESULT). Never mutates authoritative
    files and never resends an intent.
    """
    import time

    runs_root = Path(runs_root)
    base = scan_runs(runs_root)
    moment = time.time() if now is None else now
    threshold = (
        lease_module.HEARTBEAT_INTERVAL_SECONDS * lease_module.STALE_MULTIPLIER
        if stale_after is None
        else float(stale_after)
    )
    attempts: list[dict] = []
    unknown_intents: list[dict] = []
    for run_id in base["registered_runs"]:
        run_dir = runs_root / run_id
        attempts_dir = run_dir / "attempts"
        if attempts_dir.is_dir():
            for entry in sorted(attempts_dir.iterdir()):
                if not entry.is_dir() or entry.name.startswith("."):
                    continue
                record = lease_module.read_lease(entry)
                if record is None:
                    continue
                pid = int(record.get("pid", 0) or 0)
                token = str(record.get("start_token", "") or "")
                current = pid_start_token(pid) if pid > 0 else ""
                alive = bool(current)
                identity = bool(token) and current == token
                klass = lease_module.classify_lease(
                    record,
                    now=moment,
                    stale_after=threshold,
                    process_alive=alive,
                    identity_matches=identity,
                )
                attempts.append(
                    {
                        "run_id": run_id,
                        "attempt_id": entry.name,
                        "worker_id": record.get("worker_id"),
                        "pid": pid,
                        "class": klass,
                        "heartbeat_age_seconds": round(moment - float(record.get("heartbeat_at", 0)), 3),
                        "recommended_state": "INTERRUPTED" if klass != "fresh" else "RUNNING",
                        "action": "none" if klass == "fresh" else "operator_review_no_auto_resend",
                    }
                )
        stream = run_dir / "events.jsonl"
        if not stream.exists():
            continue
        try:
            records = replay(stream)
        except CorruptStream as exc:
            base["warnings"].append(f"run stream unreadable during scan ({run_id}): {exc}")
            continue
        intents: dict[str, dict] = {}
        results: set[str] = set()
        for record in records:
            kind = record.event["kind"]
            if kind == "EXTERNAL_INTENT":
                intents[str(record.payload.get("operation_id"))] = {
                    "run_id": run_id,
                    "operation_id": record.payload.get("operation_id"),
                    "seq": record.seq,
                }
            elif kind in {"EXTERNAL_RESULT", "WORKER_FINISHED", "ATTEMPT_CANCELLED"}:
                results.add(str(record.payload.get("operation_id")))
                if kind == "WORKER_FINISHED":
                    results.add(f"spawn:{record.payload.get('attempt_id')}")
                if kind == "ATTEMPT_CANCELLED":
                    results.add(f"cancel-requested:{record.payload.get('attempt_id')}")
        for operation_id, info in intents.items():
            if operation_id not in results:
                info["action"] = "no_auto_resend"
                unknown_intents.append(info)
    base["attempts"] = attempts
    base["unknown_intents"] = unknown_intents
    base["stale_attempts"] = [item for item in attempts if item["class"] != "fresh"]
    return base


def tombstoned_runs(runs_root: Path) -> list[str]:
    result: list[str] = []
    catalog = catalog_path(runs_root)
    if not catalog.exists():
        return result
    for record in replay(catalog):
        if record.event["kind"] == "RUN_TOMBSTONED":
            result.append(record.payload["run_id"])
    return result


def scan_runs(runs_root: Path) -> dict:
    """Read-only discovery scan: registered vs unregistered leftovers vs tombstoned."""
    runs_root = Path(runs_root)
    registered = set(discover_runs(runs_root))
    tombstoned = set(tombstoned_runs(runs_root))
    leftovers: list[str] = []
    if runs_root.exists():
        for entry in sorted(runs_root.iterdir()):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            if entry.name in registered or entry.name in tombstoned:
                continue
            if (entry / "manifest.json").exists() or (entry / "events.jsonl").exists():
                leftovers.append(entry.name)
    return {
        "registered_runs": sorted(registered),
        "tombstoned_runs": sorted(tombstoned),
        "unregistered_leftovers": leftovers,
        "warnings": (
            [f"unregistered leftover not scheduled: {name}" for name in leftovers]
            + [f"tombstoned run excluded: {name}" for name in sorted(tombstoned)]
        ),
    }


def recover_run(runs_root: Path, run_id: str) -> dict:
    """Explicit recovery of one run's torn tail. Corrupt complete lines fail closed.

    CR-009: the caller-supplied run_id is a path segment — it is validated and
    the resolved stream must stay inside the runs root.
    """
    from ..storage.catalog import validate_run_id

    validate_run_id(run_id)
    runs_root = Path(runs_root)
    stream = runs_root / run_id / "events.jsonl"
    if not stream.resolve().is_relative_to(runs_root.resolve()):
        raise EventStreamError(f"run stream escapes the runs root: {run_id!r}")
    if not stream.exists():
        raise EventStreamError(f"run stream not found: {stream}")
    result = recover(stream)
    return {"run_id": run_id, "torn_tail_recovered": bool(result), "detail": result}


def verify_catalog_readable(runs_root: Path) -> dict:
    catalog = catalog_path(runs_root)
    if not catalog.exists():
        return {"catalog": "missing", "records": 0}
    try:
        records = replay(catalog)
    except CorruptStream as exc:
        return {"catalog": "CORRUPT", "error": str(exc), "records": 0}
    return {"catalog": "ok", "records": len(records)}
