"""Catalog: registration, tombstones, cross-run facts (ADR-001, R15). PoC for G1.

Catalog is its own authoritative stream (catalog.jsonl) plus one global lock.
Registration order (fail-closed): global lock -> controlled run path ->
initial event durable -> RUN_REGISTERED durable -> schedulable.
Unregistered leftovers are never scheduled; tombstones exclude from discovery.
"""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from ..runtime import locks
from ..runtime.events import (
    CorruptStream,
    EventRecord,
    EventStreamError,
    IdempotencyConflict,
    append,
    replay,
)


GLOBAL_LOCK = ".catalog-global.lock"
CATALOG_NAME = "catalog.jsonl"
_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def catalog_path(runs_root: Path) -> Path:
    return runs_root / CATALOG_NAME


class RegistrationError(EventStreamError):
    pass


class RegistrationConflict(RegistrationError):
    def __init__(self, run_id: str, existing_seq: int):
        super().__init__(f"run {run_id!r} registered by another create_key at seq {existing_seq}")
        self.run_id = run_id
        self.existing_seq = existing_seq


def _global_lock(runs_root: Path) -> locks.StreamWriteLock:
    return locks.StreamWriteLock(runs_root / GLOBAL_LOCK)


def _scan_catalog(catalog: Path) -> tuple[dict[str, EventRecord], set[str]]:
    entries: dict[str, EventRecord] = {}
    tombstoned: set[str] = set()
    if not catalog.exists():
        return entries, tombstoned  # read-only probe: no lock files for missing catalog
    try:
        records = replay(catalog)
    except CorruptStream as exc:
        raise RegistrationError(f"catalog unreadable: {exc}") from exc
    for record in records:
        if record.event["kind"] == "RUN_REGISTERED":
            entries[record.payload["run_id"]] = record
        elif record.event["kind"] == "RUN_TOMBSTONED":
            run_id = record.payload["run_id"]
            entries.pop(run_id, None)
            tombstoned.add(run_id)
    return entries, tombstoned


def _registered_entries(catalog: Path) -> dict[str, EventRecord]:
    return _scan_catalog(catalog)[0]


def validate_run_id(run_id: str) -> str:
    if not _RUN_ID_RE.match(run_id or "") or ".." in run_id:
        raise RegistrationError(f"invalid run_id: {run_id!r}")
    return run_id


def validate_controlled_path(runs_root: Path, controlled_path: str) -> str:
    """Registered run path must stay inside runs_root; no absolute/.. traversal/symlink escape."""
    path = Path(controlled_path)
    if path.is_absolute() or path.drive or controlled_path.startswith(("/", "\\")):
        raise RegistrationError(f"controlled path must be relative: {controlled_path!r}")
    if any(part in {"..", ""} for part in path.parts):
        raise RegistrationError(f"controlled path traversal rejected: {controlled_path!r}")
    resolved = (runs_root / path).resolve()
    root_resolved = runs_root.resolve()
    if root_resolved != resolved and root_resolved not in resolved.parents:
        raise RegistrationError(f"controlled path escapes runs root: {controlled_path!r}")
    return str(path)


def _verify_initial_event(run_dir: Path, initial_event_hash: str) -> None:
    stream = run_dir / "events.jsonl"
    if not stream.exists():
        raise RegistrationError(
            f"registration requires a durable initial event: {run_dir}/events.jsonl missing"
        )
    try:
        records = replay(stream)
    except CorruptStream as exc:
        raise RegistrationError(f"run stream unreadable: {exc}") from exc
    if not records:
        raise RegistrationError("registration requires a non-empty initial event stream")
    if records[0].event["sha256"] != initial_event_hash:
        raise RegistrationError("initial_event_hash does not match the durable first event")


def register_run(
    runs_root: Path,
    run_id: str,
    *,
    create_key: str,
    initial_event_hash: str,
    controlled_path: str,
) -> EventRecord:
    """Idempotent registration. Same key+payload -> original; different key -> conflict."""
    catalog = catalog_path(runs_root)
    catalog.parent.mkdir(parents=True, exist_ok=True)
    # Frozen order: global lock -> controlled path -> durable initial event.
    with _global_lock(runs_root):
        validate_run_id(run_id)
        controlled = validate_controlled_path(runs_root, controlled_path)
        resolved_run_dir = (runs_root / controlled).resolve()
        _verify_initial_event(resolved_run_dir, initial_event_hash)
        entries, tombstoned = _scan_catalog(catalog)
        if run_id in tombstoned:
            raise RegistrationError(f"run {run_id!r} is tombstoned; re-registration refused")
        if run_id in entries:
            record = entries[run_id]
            if record.event.get("idempotency_key") == create_key:
                # Idempotent only when the COMPLETE payload matches (GA-008).
                if (
                    record.payload["initial_event_hash"] == initial_event_hash
                    and record.payload["controlled_relative_path"] == controlled
                ):
                    return record
                raise RegistrationError(
                    f"run {run_id!r} already registered with a different payload "
                    "(initial_event_hash or controlled_relative_path)"
                )
            raise RegistrationConflict(run_id, record.seq)
        return append(
            catalog,
            "RUN_REGISTERED",
            {
                "run_id": run_id,
                "controlled_relative_path": controlled,
                "create_key": create_key,
                "initial_event_hash": initial_event_hash,
            },
            idempotency_key=create_key,
            stream_id="catalog",
            run_id=run_id,
            visibility="private",
        )


def tombstone_run(runs_root: Path, run_id: str, reason: str) -> EventRecord:
    catalog = catalog_path(runs_root)
    with _global_lock(runs_root):
        entries, _ = _scan_catalog(catalog)
        if run_id not in entries:
            raise RegistrationError(f"run {run_id!r} is not registered")
        registration_hash = entries[run_id].event["sha256"]
        return append(
            catalog,
            "RUN_TOMBSTONED",
            {
                "run_id": run_id,
                "reason": reason,
                "registration_hash": registration_hash,
                "cleanup_intent": True,
            },
            idempotency_key=f"tombstone:{run_id}",
            stream_id="catalog",
            run_id=run_id,
            visibility="private",
        )


def discover_runs(runs_root: Path) -> list[str]:
    """Only registered, non-tombstoned runs are schedulable."""
    return sorted(_registered_entries(catalog_path(runs_root)))


def quick_rotation_allocation(
    runs_root: Path,
    worker_pair: list[str],
    *,
    allocation_key: str | None = None,
) -> EventRecord:
    """Catalog-level Quick rotation (P1-05): one generation per allocation key."""
    key = allocation_key or f"quick-rotation:{uuid.uuid4().hex}"
    catalog = catalog_path(runs_root)
    with _global_lock(runs_root):
        desired = {
            "rotation_generation_id": key,
            "worker_pair": sorted(worker_pair),
            "allocation_key": key,
        }
        for record in replay(catalog):
            if record.event["kind"] == "QUICK_ROTATION_ALLOCATED" and record.event.get(
                "idempotency_key"
            ) == key:
                if record.payload == desired:
                    return record
                raise IdempotencyConflict(key, record.seq)
        return append(
            catalog,
            "QUICK_ROTATION_ALLOCATED",
            desired,
            idempotency_key=key,
            stream_id="catalog",
            visibility="private",
        )
