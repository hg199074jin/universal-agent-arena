"""Authoritative append-only event stream (ADR-001, R13/R15). PoC for G1.

- One stream = one JSONL file (LF-delimited, UTF-8, canonical JSON).
- Envelope v1: schema_version/stream_id/run_id/seq/event_id/idempotency_key/
  prev_hash/sha256/occurred_at/kind/public_slot/attempt_id/visibility/payload.
- Hash chain: seq, prev_hash, sha256 over canonical line minus sha256.
- Companion lock only (runtime.locks); the data file is never locked.
- Readers pin the committed boundary under the same lock, then parse.
- Torn tail: append() recovers first (backup+fsync then truncate) and records
  RECOVERY_RECORDED before the new event. A corrupt complete line fails closed.
- Idempotency compares the complete mutation (kind/stream/run/visibility/
  public_slot/attempt_id/payload), not payload alone.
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
    """A complete line failed validation: refuse to read or append."""


class IdempotencyConflict(EventStreamError):
    def __init__(self, key: str, existing_seq: int):
        super().__init__(f"idempotency key {key!r} already used at seq {existing_seq}")
        self.key = key
        self.existing_seq = existing_seq


class VersionConflict(EventStreamError):
    """CAS failure: the caller wrote against a stale authoritative version.

    F-R14/§10: version checks happen INSIDE the same OS lock that appends, after
    the idempotency lookup — so a legitimate replay of an already-committed
    operation still returns the original result even when the stream has moved
    on, while a genuinely stale NEW write is refused (never a silent overwrite).
    """

    def __init__(self, expected: int, actual: int):
        super().__init__(f"version conflict: expected seq {expected}, actual {actual}")
        self.expected = expected
        self.actual = actual


# Creation/mutation/external-intent events must carry an idempotency key.
REQUIRES_IDEMPOTENCY = {
    "INGEST_FROZEN",
    "REVIEW_COMPLETED",
    "RUN_CREATED",
    "RUN_REGISTERED",
    "RUN_TOMBSTONED",
    "INPUT_FROZEN",
    "RUN_STATE_CHANGED",
    "SLOT_ASSIGNED",
    "ATTEMPT_CREATED",
    "REPLAY_REQUESTED",
    "EXTERNAL_INTENT",
    "EXTERNAL_RESULT",
    "RESULT_FROZEN",
    "VERDICT_FROZEN",
    "DELIVERY_VERSION_CREATED",
    "DELIVERY_VERSION_SUPERSEDED",
    "DELIVERY_VALIDATED",
    "BASELINE_FROZEN",
    "CLAIM_SUPPORT_RECORDED",
    "DISPUTE_RECORDED",
    "JUDGE_REVIEW_RECORDED",
    "ARBITRATION_RECORDED",
    "DEEP_REVIEW_COMPLETED",
    "REVIEW_BUDGET_REACHED",
    "BUILD_APPLY_FAILED",
    "APPLY_REJECTED",
    "EXPORT_REFUSED",
    "BUILD_APPLY_PLANNED",
    "BUILD_APPLY_APPROVED",
    "BUILD_APPLY_APPLIED",
    "BUILD_APPLY_VERIFIED",
    "DELIVERY_EXPORTED",
    "PLAN_FROZEN",
    "ESCALATION_APPROVED",
    "ESCALATION_REJECTED",
    "RUN_ESCALATED",
    "USAGE_RECORDED",
    "STRATEGY_BUDGET_REACHED",
    "PACK_IMPORTED",
    "TEAM_INTEGRATION_PENDING",
    "TEAM_INTEGRATION_DECIDED",
    "GOLDEN_CASE_IMPORTED",
    "GOLDEN_CASE_CONFIRMED",
    "GOLDEN_CASE_TOMBSTONED",
    "ORACLE_VIEWED",
    "TRACK_CREATED",
    "TRIAL_CREATED",
    "TRIAL_LINKED",
    "TRACK_TOMBSTONED",
    "TRIAL_TOMBSTONED",
    "DECISION_RECORDED",
    "BUILD_POSTRUN_VERIFIED",
    "CHECK_COMPLETED",
    "QUICK_ROTATION_ALLOCATED",
    # RC01/RC02: the frozen budget plan and every budget mutation are durable
    # events; ledger.json is only a derived cache of this projection.
    "BUDGET_PLAN_FROZEN",
    "BUDGET_CHARGED",
    "BUDGET_RELEASED",
    "BUDGET_MARKED_REACHED",
}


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


def _no_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CorruptStream(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def _parse_event(line: str) -> dict:
    try:
        return json.loads(line, object_pairs_hook=_no_duplicate_keys)
    except json.JSONDecodeError as exc:
        raise CorruptStream(f"invalid event JSON: {exc}") from exc


def _valid_timestamp(value: str) -> bool:
    if not isinstance(value, str) or not value.endswith("Z"):
        return False
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        return False
    return parsed.tzinfo is not None


def _parse_line(line: str, expected_seq: int | None, expected_prev: str | None) -> EventRecord:
    event = _parse_event(line)
    # Strict int check: True == 1 would otherwise pass.
    if type(event.get("schema_version")) is not int or event.get("schema_version") != 1:
        raise CorruptStream(f"unsupported event schema_version: {event.get('schema_version')!r}")
    required = {
        "seq": int,
        "event_id": str,
        "kind": str,
        "visibility": str,
        "payload": dict,
        "sha256": str,
        "stream_id": str,
        "occurred_at": str,
    }
    for name, expected_type in required.items():
        if name not in event:
            raise CorruptStream(f"event envelope missing field {name!r}")
        value = event[name]
        if not isinstance(value, expected_type) or isinstance(value, bool):
            raise CorruptStream(f"event field {name!r} has wrong type")
    if not _valid_timestamp(event["occurred_at"]):
        raise CorruptStream(f"invalid occurred_at: {event['occurred_at']!r}")
    # Nullable fields are part of Envelope v1: they must be present (null allowed).
    for nullable in ("run_id", "public_slot", "attempt_id", "idempotency_key", "prev_hash"):
        if nullable not in event:
            raise CorruptStream(f"event envelope missing nullable field {nullable!r}")
        if event[nullable] is not None and not isinstance(event[nullable], str):
            raise CorruptStream(f"event field {nullable!r} must be string or null")
    if event["visibility"] not in {"private", "public"}:
        raise CorruptStream(f"invalid visibility: {event['visibility']!r}")
    if event["kind"] in REQUIRES_IDEMPOTENCY and not event["idempotency_key"]:
        raise CorruptStream(f"event kind {event['kind']!r} requires an idempotency_key")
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


def _parse_records(data: bytes) -> list[EventRecord]:
    """Split ONLY on LF. str.splitlines() would split on U+2028/U+2029 etc."""
    records: list[EventRecord] = []
    expected_seq: int | None = None
    expected_prev: str | None = None
    seen_ids: set[str] = set()
    if not data:
        return records
    boundary = data.rfind(b"\n")
    if boundary < 0:
        return records  # no committed line
    for raw in data[: boundary + 1].split(b"\n"):
        if raw == b"":
            continue
        try:
            line = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CorruptStream(f"event line is not valid UTF-8: {exc}") from exc
        record = _parse_line(line, expected_seq, expected_prev)
        if record.event_id in seen_ids:
            raise CorruptStream(f"duplicate event_id: {record.event_id!r}")
        seen_ids.add(record.event_id)
        records.append(record)
        expected_seq = records[-1].seq + 1
        expected_prev = records[-1].event["sha256"]
    return records


def _read_records(stream: Path) -> list[EventRecord]:
    """Parse the whole committed file. Caller must hold the companion lock."""
    if not stream.exists():
        return []
    data = stream.read_bytes()
    end = data.rfind(b"\n")
    committed = data[: end + 1] if end >= 0 else b""
    return _parse_records(committed)


@dataclass
class LockedStream:
    """Authoritative view of one stream while StreamWriteLock is held.

    ``records`` is the validated committed history *including* a
    RECOVERY_RECORDED event when a torn tail was recovered by this read.
    """

    stream: Path
    stream_id: str
    run_id: str | None
    records: list[EventRecord]
    recovery: dict | None = None

    @property
    def last(self) -> EventRecord | None:
        return self.records[-1] if self.records else None


def read_recover_locked(
    stream: Path,
    *,
    stream_id: str | None = None,
    run_id: str | None = None,
) -> LockedStream:
    """Read + recover a stream. The caller MUST hold StreamWriteLock(stream).

    RC03/contract B1: the complete-line hash chain is validated FIRST; only
    then is a torn tail backed up and truncated. The RECOVERY_RECORDED event is
    written immediately, before any idempotency or CAS decision by the caller,
    so a replay or a conflicting mutation can never erase the recovery fact.
    """
    stream.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = stream.read_bytes() if stream.exists() else b""
    end = data.rfind(b"\n")
    complete = data[: end + 1] if end >= 0 else b""
    tail = data[end + 1:] if end >= 0 else data
    # Fail closed on a corrupt *complete* line BEFORE mutating the file.
    records = _parse_records(complete)
    sid = stream_id or stream.stem
    recovery = None
    if tail:
        backup = _fsync_backup(stream, tail)
        _truncate_to(stream, complete)
        last = records[-1] if records else None
        event = _make_event(
            stream_id=sid,
            run_id=run_id,
            seq=(last.seq + 1) if last else 1,
            kind="RECOVERY_RECORDED",
            payload={
                "reason": "torn_tail",
                "tail_bytes": len(tail),
                "backup_name": backup.name,
                "tail_sha256": hashlib.sha256(tail).hexdigest(),
            },
            visibility="private",
            idempotency_key=None,
            prev_hash=last.event["sha256"] if last else None,
            public_slot=None,
            attempt_id=None,
        )
        _write_event(stream, event)
        records.append(EventRecord(seq=event["seq"], event_id=event["event_id"], event=event))
        recovery = {
            "tail_bytes": len(tail),
            "backup_name": backup.name,
            "tail_sha256": hashlib.sha256(tail).hexdigest(),
            "seq": event["seq"],
        }
    return LockedStream(stream=stream, stream_id=sid, run_id=run_id, records=records, recovery=recovery)


def _find_idempotent(
    records: list[EventRecord],
    *,
    kind: str,
    stream_id: str,
    run_id: str | None,
    visibility: str,
    public_slot: str | None,
    attempt_id: str | None,
    payload: dict,
    idempotency_key: str | None,
) -> EventRecord | None:
    if not idempotency_key:
        return None
    incoming = {
        "kind": kind,
        "stream_id": stream_id,
        "run_id": run_id,
        "visibility": visibility,
        "public_slot": public_slot,
        "attempt_id": attempt_id,
        "payload": payload,
    }
    for record in records:
        if record.event.get("idempotency_key") != idempotency_key:
            continue
        if _mutation_fingerprint(record.event) == _mutation_fingerprint(incoming):
            return record
        raise IdempotencyConflict(idempotency_key, record.seq)
    return None


def append_locked(
    view: LockedStream,
    kind: str,
    payload: dict,
    *,
    idempotency_key: str | None = None,
    visibility: str = "private",
    public_slot: str | None = None,
    attempt_id: str | None = None,
    expected_version: int | None = None,
) -> EventRecord:
    """Append one event using an already-locked, validated stream view.

    Performs the idempotency lookup and CAS inside the caller's transaction so
    a reserve-only decision (RC01) can be one atomic write, not a read followed
    by a separate public append.
    """
    if kind in REQUIRES_IDEMPOTENCY and not idempotency_key:
        raise EventStreamError(f"idempotency_key is required for event kind {kind!r}")
    existing = _find_idempotent(
        view.records,
        kind=kind,
        stream_id=view.stream_id,
        run_id=view.run_id,
        visibility=visibility,
        public_slot=public_slot,
        attempt_id=attempt_id,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if existing is not None:
        return existing
    last = view.last
    actual = last.seq if last else 0
    if expected_version is not None:
        if isinstance(expected_version, bool) or not isinstance(expected_version, int):
            raise EventStreamError("expected_version must be an integer")
        if expected_version < 0:
            raise EventStreamError("expected_version must be non-negative")
        if expected_version != actual:
            raise VersionConflict(expected_version, actual)
    event = _make_event(
        stream_id=view.stream_id,
        run_id=view.run_id,
        seq=actual + 1,
        kind=kind,
        payload=payload,
        visibility=visibility,
        idempotency_key=idempotency_key,
        prev_hash=last.event["sha256"] if last else None,
        public_slot=public_slot,
        attempt_id=attempt_id,
    )
    _write_event(view.stream, event)
    record = EventRecord(seq=event["seq"], event_id=event["event_id"], event=event)
    view.records.append(record)
    return record


def replay(stream: Path) -> list[EventRecord]:
    """Validate the whole chain read at a pinned committed boundary."""
    if not stream.exists():
        return []  # read-only absence: never create lock files for a missing stream
    with locks.ReadBoundary(stream) as boundary:
        data = stream.read_bytes()[: boundary.committed_bytes]
    return _parse_records(data)


def last_record(stream: Path) -> EventRecord | None:
    records = replay(stream)
    return records[-1] if records else None


def _fsync_backup(stream: Path, tail: bytes) -> Path:
    backup = stream.with_name(stream.name + ".recovery-tail-" + uuid.uuid4().hex[:8])
    with backup.open("wb") as handle:
        handle.write(tail)
        handle.flush()
        os.fsync(handle.fileno())
    backup.chmod(0o600)
    return backup


def _truncate_to(stream: Path, complete: bytes) -> None:
    """CR-006: truncate IN PLACE — never rewrite via open("wb").

    ``open("wb")`` truncates the file to 0 BEFORE the complete prefix is
    rewritten, so a crash (or a concurrent bounded reader) between the two
    steps loses the authoritative stream. ``r+b`` + ``truncate`` keeps the
    committed prefix bytes untouched and the same inode; the file must already
    exist because ``tail`` is non-empty.
    """
    with stream.open("r+b") as handle:
        handle.truncate(len(complete))
        handle.flush()
        os.fsync(handle.fileno())


def _mutation_fingerprint(event: dict) -> str:
    return canonical(
        {
            "kind": event["kind"],
            "stream_id": event["stream_id"],
            "run_id": event.get("run_id"),
            "visibility": event["visibility"],
            "public_slot": event.get("public_slot"),
            "attempt_id": event.get("attempt_id"),
            "payload": event["payload"],
        }
    )


def _make_event(
    *,
    stream_id: str,
    run_id: str | None,
    seq: int,
    kind: str,
    payload: dict,
    visibility: str,
    idempotency_key: str | None,
    prev_hash: str | None,
    public_slot: str | None,
    attempt_id: str | None,
    event_id: str | None = None,
) -> dict:
    event = {
        "schema_version": 1,
        "stream_id": stream_id,
        "run_id": run_id,
        "seq": seq,
        "event_id": event_id or uuid.uuid4().hex,
        "idempotency_key": idempotency_key,
        "prev_hash": prev_hash,
        "occurred_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "kind": kind,
        "public_slot": public_slot,
        "attempt_id": attempt_id,
        "visibility": visibility,
        "payload": payload,
    }
    event["sha256"] = _line_sha256(canonical({k: v for k, v in event.items() if k != "sha256"}))
    return event


def _write_event(stream: Path, event: dict) -> EventRecord:
    line = canonical(event) + "\n"
    with stream.open("ab") as handle:
        handle.write(line.encode("utf-8"))
        handle.flush()
        os.fsync(handle.fileno())
    return EventRecord(seq=event["seq"], event_id=event["event_id"], event=event)


def append(
    stream: Path,
    kind: str,
    payload: dict,
    *,
    idempotency_key: str | None = None,
    stream_id: str | None = None,
    run_id: str | None = None,
    visibility: str = "private",
    public_slot: str | None = None,
    attempt_id: str | None = None,
    expected_version: int | None = None,
) -> EventRecord:
    """Append one event.

    ``expected_version`` (optional) makes this a compare-and-set write: it must
    equal the stream's current committed seq. Checked AFTER the idempotency
    lookup and inside the same lock (a replay still returns the original
    record); a stale new write raises VersionConflict.
    """
    if kind in REQUIRES_IDEMPOTENCY and not idempotency_key:
        raise EventStreamError(f"idempotency_key is required for event kind {kind!r}")
    with locks.StreamWriteLock(stream):
        view = read_recover_locked(stream, stream_id=stream_id, run_id=run_id)
        return append_locked(
            view,
            kind,
            payload,
            idempotency_key=idempotency_key,
            visibility=visibility,
            public_slot=public_slot,
            attempt_id=attempt_id,
            expected_version=expected_version,
        )


def recover(stream: Path) -> dict | None:
    """Explicit recovery: back up+truncate a torn tail and record the fact."""
    with locks.StreamWriteLock(stream):
        if not stream.exists():
            return None
        view = read_recover_locked(stream)
        if view.recovery is None:
            return None
        return {"recovered": True, "seq": view.recovery["seq"], "backup_name": view.recovery["backup_name"]}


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
