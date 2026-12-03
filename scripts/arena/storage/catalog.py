"""Catalog: registration, tombstones, cross-run facts (ADR-001, R15). PoC for G1.

Catalog is its own authoritative stream (catalog.jsonl) plus one global lock.
Registration order (fail-closed): global lock -> controlled run path ->
initial event durable -> RUN_REGISTERED durable -> schedulable.
Unregistered leftovers are never scheduled; tombstones exclude from discovery.
"""
from __future__ import annotations

import json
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


def _registered_entries(catalog: Path) -> dict[str, EventRecord]:
    entries: dict[str, EventRecord] = {}
    try:
        records = replay(catalog)
    except CorruptStream as exc:
        raise RegistrationError(f"catalog unreadable: {exc}") from exc
    for record in records:
        if record.event["kind"] == "RUN_REGISTERED":
            entries[record.payload["run_id"]] = record
        elif record.event["kind"] == "RUN_TOMBSTONED":
            entries.pop(record.payload["run_id"], None)
    return entries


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
    with _global_lock(runs_root):
        entries = _registered_entries(catalog)
        if run_id in entries:
            record = entries[run_id]
            if record.event.get("idempotency_key") == create_key:
                if record.payload["initial_event_hash"] == initial_event_hash:
                    return record
                raise RegistrationError(
                    f"run {run_id!r} already registered with different initial hash"
                )
            raise RegistrationConflict(run_id, record.seq)
        return append(
            catalog,
            "RUN_REGISTERED",
            {
                "run_id": run_id,
                "controlled_relative_path": controlled_path,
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
        entries = _registered_entries(catalog)
        if run_id not in entries:
            raise RegistrationError(f"run {run_id!r} is not registered")
        return append(
            catalog,
            "RUN_TOMBSTONED",
            {"run_id": run_id, "reason": reason, "cleanup_intent": True},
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
        desired = {"rotation_generation_id": key, "worker_pair": sorted(worker_pair)}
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
