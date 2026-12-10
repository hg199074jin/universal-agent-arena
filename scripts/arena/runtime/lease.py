"""Per-attempt heartbeat lease (GA-007 / T05).

Operational liveness marker only: `attempts/<attempt_id>/lease.json` is
rewritten every heartbeat interval by the runner while the attempt runs.
A lease is non-authoritative (R13): it never authorizes cleanup, acceptance,
budget release or replay. Readers classify freshness and process identity
conservatively; stale or identity-mismatched attempts must be treated as
INTERRUPTED-worthy and unknown intents are never auto-resent.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

HEARTBEAT_INTERVAL_SECONDS = 5
STALE_MULTIPLIER = 3


def lease_path(attempt_dir: Path) -> Path:
    return Path(attempt_dir) / "lease.json"


def write_lease(
    attempt_dir: Path,
    *,
    run_id: str,
    worker_id: str,
    attempt_id: str,
    pid: int,
    start_token: str,
    now: float | None = None,
) -> dict:
    attempt_dir = Path(attempt_dir)
    attempt_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = {
        "run_id": run_id,
        "worker_id": worker_id,
        "attempt_id": attempt_id,
        "pid": int(pid),
        "start_token": start_token,
        "heartbeat_at": time.time() if now is None else now,
        "interval_seconds": HEARTBEAT_INTERVAL_SECONDS,
    }
    path = lease_path(attempt_dir)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)
    return payload


def read_lease(attempt_dir: Path) -> dict | None:
    try:
        data = json.loads(lease_path(attempt_dir).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def classify_lease(
    record: dict | None,
    *,
    now: float,
    stale_after: float,
    process_alive: bool,
    identity_matches: bool,
) -> str:
    """One of: fresh / stale_live_pid / stale_dead_pid / identity_mismatch / missing."""
    if record is None:
        return "missing"
    if not identity_matches:
        # PID alive but start token differs: a reused PID is NOT this attempt.
        return "identity_mismatch"
    age = now - float(record.get("heartbeat_at", 0))
    if age <= stale_after:
        return "fresh"
    return "stale_live_pid" if process_alive else "stale_dead_pid"
