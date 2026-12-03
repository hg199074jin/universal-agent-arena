"""SQLite derived index only (R14): rebuildable, never authoritative. PoC for G1.

Rebuild = close connections, discard DB/WAL/SHM, replay catalog + run streams,
rebuild equivalently (state, slots, verdicts, versions, tombstones). Authoritative
CLI never depends on the DB; index loss is never "empty history".
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ..runtime.events import CorruptStream, replay
from .catalog import catalog_path, discover_runs

INDEX_SCHEMA_VERSION = 1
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


def rebuild_index(runs_root: Path, db_path: Path) -> dict:
    """Drop the DB, replay authoritative logs, return rebuild summary."""
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(db_path) + suffix)
        if candidate.exists():
            candidate.unlink()
    connection = _connect(db_path)
    try:
        connection.execute("DELETE FROM runs")
        connection.execute("DELETE FROM tombstones")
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
    if not db_path.exists():
        return "MISSING"
    connection = sqlite3.connect(db_path)
    try:
        row = connection.execute(
            "SELECT value FROM index_meta WHERE key='index_schema_version'"
        ).fetchone()
    finally:
        connection.close()
    if not row or row[0] != str(INDEX_SCHEMA_VERSION):
        return "STALE"
    return "OK"


def indexed_runs(db_path: Path) -> list[dict]:
    if index_state(db_path) != "OK":
        raise IndexRebuildError(
            f"index unusable ({index_state(db_path)}); rebuild before querying"
        )
    connection = sqlite3.connect(db_path)
    try:
        rows = connection.execute(
            "SELECT run_id, run_state, workspace_type, last_seq FROM runs "
            "WHERE tombstoned=0 ORDER BY run_id"
        ).fetchall()
    finally:
        connection.close()
    return [
        {"run_id": row[0], "run_state": row[1], "workspace_type": row[2], "last_seq": row[3]}
        for row in rows
    ]
