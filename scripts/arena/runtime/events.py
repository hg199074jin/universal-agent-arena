"""Authoritative append-only event stream (ADR-001, R13/R15). PoC for G1.

- One stream = one JSONL file (LF-delimited, UTF-8, canonical JSON).
- Hash chain: seq, prev_hash, sha256 over canonical line minus sha256.
- Companion locks only (runtime.locks); data file never locked.
- Readers pin the committed boundary under a short lock, then parse.
- Recovery: torn tail may be backed up+truncated under the write lock;
  a corrupt complete line (hash mismatch) fails closed.
- Idempotency: same key + same payload returns the committed event;
  same key + different payload raises IdempotencyConflict.
"""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import locks


class EventStreamError(RuntimeError):
    pass


class CorruptStream(EventStreamError):
    """A complete line failed hash validation: refuse to read or append."""


class IdempotencyConflict(EventStreamError):
    def __init__(self, key: str, existing_seq: int):
        super().__init__(f"idempotency key {key!r} already used at seq {existing_seq}")
        self.key = key
        self.existing_seq = existing_seq


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _line_sha256(canonical_line: str) -> str:
    return hashlib.sha256(canonical_line.encode("utf-8")).hexdigest()


@dataclass
class EventRecord:
    seq: int
    event_id: str
    event: dict
    raw_line: str = ""

    @property
    def payload(self) -> dict:
        return self.event["payload"]


def _parse_line(line: str, expected_seq: int | None, expected_prev: str | None) -> EventRecord:
    event = json.loads(line)
    if expected_seq is None:
        if event.get("seq") != 1:
            raise CorruptStream(f"first seq must be 1, got {event.get('seq')}")
    elif event.get("seq") != expected_seq:
        raise CorruptStream(f"seq mismatch: expected {expected_seq}, got {event.get('seq')}")
    if event.get("prev_hash") != expected_prev:
        raise CorruptStream("prev_hash mismatch: chain broken")
    calc = _line_sha256(canonical({k: v for k, v in event.items() if k != "sha256"}))
    if event.get("sha256") != calc:
        raise CorruptStream("sha256 mismatch: line tampered")
    return EventRecord(seq=event["seq"], event_id=event["event_id"], event=event, raw_line=line)


def replay(stream: Path, recovery: bool = False) -> list[EventRecord]:
    """Validate the whole chain; optionally recover a torn tail first."""
    if recovery:
        _recover_tail(stream)
    records: list[EventRecord] = []
    expected_seq: int | None = None
    expected_prev: str | None = None
    if stream.exists():
        with locks.ReadBoundary(stream) as boundary:
            data = stream.read_bytes()[: boundary.committed_bytes]
    else:
        data = b""
    for raw in data.decode("utf-8").splitlines(keepends=True):
        line = raw.rstrip("\n")
        if not line:
            continue
        records.append(_parse_line(line, expected_seq, expected_prev))
        expected_seq = records[-1].seq + 1
        expected_prev = records[-1].event["sha256"]
    return records


def last_record(stream: Path) -> EventRecord | None:
    records = replay(stream)
    return records[-1] if records else None


def _recover_tail(stream: Path) -> None:
    """Under the write lock: back up and truncate an incomplete final line."""
    with locks.StreamWriteLock(stream):
        if not stream.exists():
            return
        data = stream.read_bytes()
        end = data.rfind(b"\n")
        if end == -1:
            complete = b""
        else:
            complete = data[: end + 1]
        tail = data[end + 1:] if end >= 0 else data
        if tail:
            backup = stream.with_name(stream.name + ".recovery-tail-" + uuid.uuid4().hex[:8])
            backup.write_bytes(tail)
            backup.chmod(0o600)
            with stream.open("wb") as handle:
                handle.write(complete)
                handle.flush()
                os.fsync(handle.fileno())
            raise EventStreamError(
                f"torn tail recovered: {len(tail)} bytes backed up to {backup.name}"
            )
        return


def append(
    stream: Path,
    kind: str,
    payload: dict,
    *,
    idempotency_key: str | None = None,
    stream_id: str | None = None,
    run_id: str | None = None,
    visibility: str = "private",
) -> EventRecord:
    with locks.StreamWriteLock(stream):
        events_dir = stream.parent
        events_dir.mkdir(parents=True, exist_ok=True)
        last = last_record(stream)
        if last is not None:
            if idempotency_key:
                for record in replay(stream):
                    if record.event.get("idempotency_key") == idempotency_key:
                        existing = canonical(record.event["payload"])
                        if existing == canonical(payload):
                            return record
                        raise IdempotencyConflict(idempotency_key, record.seq)
        seq = 1 if last is None else last.seq + 1
        event = {
            "schema_version": 1,
            "stream_id": stream_id or stream.stem,
            "run_id": run_id,
            "seq": seq,
            "event_id": uuid.uuid4().hex,
            "idempotency_key": idempotency_key,
            "prev_hash": None if last is None else last.event["sha256"],
            "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "kind": kind,
            "visibility": visibility,
            "payload": payload,
        }
        event["sha256"] = _line_sha256(canonical({k: v for k, v in event.items() if k != "sha256"}))
        line = canonical(event) + "\n"
        with stream.open("ab") as handle:
            handle.write(line.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        return EventRecord(seq=seq, event_id=event["event_id"], event=event)


@dataclass
class StreamState:
    last_seq: int = 0
    last_hash: str | None = None
    count: int = 0
    seen_keys: dict[str, int] = field(default_factory=dict)

    @classmethod
    def load(cls, stream: Path) -> StreamState:
        state = cls()
        for record in replay(stream):
            state.count += 1
            state.last_seq = record.seq
            state.last_hash = record.event["sha256"]
            key = record.event.get("idempotency_key")
            if key:
                state.seen_keys[key] = record.seq
        return state


def expected_version(stream: Path) -> int:
    return StreamState.load(stream).last_seq
