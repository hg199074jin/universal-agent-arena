"""Recovery and leftover scanning (R15/T11/T13).

Unregistered run directories are never scheduled; tombstones exclude from
discovery; a torn tail is backed up and truncated only via explicit recovery.
"""
from __future__ import annotations

from pathlib import Path

from ..storage.catalog import catalog_path, discover_runs
from .events import CorruptStream, EventStreamError, replay, recover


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
    """Explicit recovery of one run's torn tail. Corrupt complete lines fail closed."""
    stream = Path(runs_root) / run_id / "events.jsonl"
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
