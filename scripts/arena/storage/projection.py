"""SQLite derived index only (R14): rebuildable, never authoritative. PoC for G1.

Rebuild coordination (CR-008): a rebuild marker makes INDEX_REBUILDING visible;
the new index is built into a temporary file and switched in atomically, so an
interrupted rebuild leaves the previous index intact. The authoritative CLI
never depends on the DB; index loss is never "empty history".
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

from ..runtime.events import CorruptStream, replay
from ..runtime.locks import LockTimeout, StreamWriteLock
from .catalog import catalog_path, discover_runs

INDEX_SCHEMA_VERSION = 1
_READ_LOCK_TIMEOUT = 0.5
_REBUILD_LOCK_TIMEOUT = 60.0
_SCHEMA = """
CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    run_state TEXT NOT NULL,
    tombstoned INTEGER NOT NULL,
    workspace_type TEXT,
    last_seq INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS tombstones (
    run_id TEXT PRIMARY KEY,
    event_seq INTEGER NOT NULL,
    reason TEXT NOT NULL
);
"""


class IndexRebuildError(RuntimeError):
    pass


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.executescript(_SCHEMA)
    return connection


def _marker(db_path: Path) -> Path:
    return db_path.with_name(db_path.name + ".rebuild.marker")


def _stream_run_state(run_dir: Path) -> tuple[str, str | None, int]:
    state = "CREATED"
    workspace_type = None
    last_seq = 0
    for record in replay(run_dir / "events.jsonl"):
        kind = record.event["kind"]
        if kind == "RUN_STATE_CHANGED":
            state = record.payload["to"]
        elif kind == "INPUT_FROZEN":
            workspace_type = record.payload.get("workspace_type")
        last_seq = record.seq
    return state, workspace_type, last_seq


def _index_lock(db_path: Path, timeout: float) -> StreamWriteLock:
    """Rebuild/read mutex: companion lock file, DB data file never locked."""
    return StreamWriteLock(db_path, timeout=timeout)


def _checkpoint_and_clear_sidecars(db_path: Path) -> None:
    """Caller holds the index lock exclusively: no live connections remain."""
    if db_path.exists():
        try:
            connection = sqlite3.connect(db_path)
            try:
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            finally:
                connection.close()
        except sqlite3.DatabaseError:
            pass  # corrupt old index: sidecars are discarding anyway
    for suffix in ("-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            try:
                candidate.unlink()
            except OSError:
                pass


def rebuild_index(runs_root: Path, db_path: Path) -> dict:
    """Build a fresh index in a temp file, then atomically switch it in.

    Holds the index lock for the whole rebuild: readers see INDEX_REBUILDING
    (lock timeout) instead of a half-rebuilt or missing history.
    """
    marker = _marker(db_path)
    marker.parent.mkdir(parents=True, exist_ok=True)
    temp_db = db_path.with_name(db_path.name + ".tmp-" + uuid.uuid4().hex[:8])
    try:
        with _index_lock(db_path, timeout=_REBUILD_LOCK_TIMEOUT):
            # CR-026: the marker lives entirely inside the lock window. A
            # marker written before acquiring the lock would (a) report
            # INDEX_REBUILDING for a waiter that may never get the lock and
            # (b) be unlinked by that waiter's cleanup while the real holder
            # is still rebuilding. Write it after the lock is held and remove
            # it in an inner finally BEFORE the lock is released.
            marker.write_text(json.dumps({"pid": os.getpid(), "started_at": time.time()}), encoding="utf-8", newline="\n")
            try:
                connection = _connect(temp_db)
                try:
                    catalog = catalog_path(runs_root)
                    try:
                        catalog_records = replay(catalog)
                    except CorruptStream as exc:
                        raise IndexRebuildError(f"catalog unreadable during rebuild: {exc}") from exc
                    for record in catalog_records:
                        if record.event["kind"] == "RUN_REGISTERED":
                            relative = record.payload["controlled_relative_path"]
                            run_dir = runs_root / relative
                            state, workspace_type, last_seq = _stream_run_state(run_dir)
                            connection.execute(
                                "INSERT OR REPLACE INTO runs VALUES (?,?,0,?,?)",
                                (record.payload["run_id"], state, workspace_type, last_seq),
                            )
                        elif record.event["kind"] == "RUN_TOMBSTONED":
                            connection.execute(
                                "INSERT OR REPLACE INTO tombstones VALUES (?,?,?)",
                                (record.payload["run_id"], record.seq, record.payload["reason"]),
                            )
                            connection.execute(
                                "UPDATE runs SET tombstoned=1 WHERE run_id=?",
                                (record.payload["run_id"],),
                            )
                    connection.execute(
                        "INSERT OR REPLACE INTO index_meta VALUES ('index_schema_version', ?)",
                        (str(INDEX_SCHEMA_VERSION),),
                    )
                    connection.commit()
                finally:
                    connection.close()
                _checkpoint_and_clear_sidecars(db_path)
                os.replace(temp_db, db_path)
            finally:
                try:
                    marker.unlink()
                except FileNotFoundError:
                    pass
    finally:
        for leftover in (temp_db, Path(str(temp_db) + "-wal"), Path(str(temp_db) + "-shm")):
            if leftover.exists():
                try:
                    leftover.unlink()
                except OSError:
                    pass
    return {
        "index_schema_version": INDEX_SCHEMA_VERSION,
        "registered_runs": discover_runs(runs_root),
        "tombstoned": _tombstoned(runs_root),
    }


def _tombstoned(runs_root: Path) -> list[str]:
    result: list[str] = []
    for record in replay(catalog_path(runs_root)):
        if record.event["kind"] == "RUN_TOMBSTONED":
            result.append(record.payload["run_id"])
    return result


def index_state(db_path: Path) -> str:
    if _marker(db_path).exists():
        return "INDEX_REBUILDING"
    if not db_path.exists():
        return "MISSING"  # read-only probe: no lock files when the index is absent
    try:
        with _index_lock(db_path, timeout=_READ_LOCK_TIMEOUT):
            try:
                connection = sqlite3.connect(db_path)
                try:
                    row = connection.execute(
                        "SELECT value FROM index_meta WHERE key='index_schema_version'"
                    ).fetchone()
                finally:
                    connection.close()
            except sqlite3.DatabaseError:
                return "STALE"
    except LockTimeout:
        return "INDEX_REBUILDING"
    if not row or row[0] != str(INDEX_SCHEMA_VERSION):
        return "STALE"
    return "OK"


def indexed_runs(db_path: Path) -> list[dict]:
    state = index_state(db_path)
    if state != "OK":
        raise IndexRebuildError(
            f"index unusable ({state}); rebuild before querying"
        )
    try:
        with _index_lock(db_path, timeout=_READ_LOCK_TIMEOUT):
            connection = sqlite3.connect(db_path)
            try:
                rows = connection.execute(
                    "SELECT run_id, run_state, workspace_type, last_seq FROM runs "
                    "WHERE tombstoned=0 ORDER BY run_id"
                ).fetchall()
            finally:
                connection.close()
    except (LockTimeout, sqlite3.DatabaseError) as exc:
        raise IndexRebuildError(f"index unusable during query: {exc}") from exc
    return [
        {"run_id": row[0], "run_state": row[1], "workspace_type": row[2], "last_seq": row[3]}
        for row in rows
    ]
