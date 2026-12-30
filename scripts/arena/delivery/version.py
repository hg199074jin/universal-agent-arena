"""DeliveryVersion and Decision records: append-only, versioned, conflict-aware."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DELIVERY_STATE_DRAFT = "DRAFT"
DELIVERY_STATE_READY = "READY"
DELIVERY_STATE_APPROVED = "APPROVED"
DELIVERY_STATE_SUPERSEDED = "SUPERSEDED"

VALID_DECISION_TYPES = {"accept", "reject", "amend", "override"}


class DeliveryError(RuntimeError):
    pass


class DecisionError(DeliveryError):
    pass


MAX_DELIVERY_ID_LENGTH = 128


def validate_delivery_id(delivery_id: Any) -> str:
    """Shared delivery-id validation (web + CLI + every writer).

    A delivery_id becomes a filesystem path component (`deliveries/<id>` and
    `<id>-v<N>.json`). It must therefore be a SIMPLE NAME: no separators, no
    traversal components, no absolute starts, no wildcards, bounded length.
    Without this shared gate, `POST /deliver {delivery_id: "../x"}` writes
    outside the run directory (the /exports sibling defect, fixed once here
    for every path).
    """
    if not isinstance(delivery_id, str) or not delivery_id:
        raise DeliveryError("delivery_id must be a non-empty string")
    if len(delivery_id) > MAX_DELIVERY_ID_LENGTH:
        raise DeliveryError(f"delivery_id exceeds {MAX_DELIVERY_ID_LENGTH} characters")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", delivery_id):
        raise DeliveryError(
            "delivery_id must be a simple name without path, traversal or wildcard characters"
        )
    return delivery_id


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _atomic(path: Path, payload: Any) -> None:
    import os
    import uuid

    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _file_sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class RunContext:
    """Minimal read/write surface over a run for delivery records."""

    def __init__(self, run_dir: Path):
        self.run_dir = Path(run_dir)
        self.decisions_path = self.run_dir / "decisions.jsonl"
        self.deliveries_dir = self.run_dir / "deliveries"
        self.decisions_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    def append_event(self, kind: str, payload: dict, *, key: str, visibility: str = "public") -> None:
        from ..runtime import lifecycle

        class _Run:
            pass

        run = _Run()
        run.run_dir = self.run_dir
        run.manifest = {"run_id": self.run_dir.name}
        lifecycle.append_run_event(run, kind, payload, key=key, visibility=visibility)

    def load_decisions(self) -> list[dict]:
        """Decisions projected from the AUTHORITATIVE events, then the file.

        RC03: ``decisions.jsonl`` is a projection. The DECISION_RECORDED event
        carries the full decision content and its hash, so an event exists even
        when the projection write crashed. Legacy runs without events fall back
        to the file; when both exist, the event version wins by decision_id.
        """
        from ..runtime.events import replay

        decisions: dict[str, dict] = {}
        events_path = self.run_dir / "events.jsonl"
        if events_path.exists():
            for record in replay(events_path):
                if record.event.get("kind") != "DECISION_RECORDED":
                    continue
                payload = record.event.get("payload") or {}
                decision = payload.get("decision")
                if not isinstance(decision, dict):
                    continue
                expected = payload.get("decision_sha256")
                actual = hashlib.sha256(
                    _canonical(decision).encode("utf-8")
                ).hexdigest()
                if expected != actual:
                    raise DecisionError("a DECISION_RECORDED event is tampered")
                decisions[str(decision.get("decision_id"))] = decision
        if self.decisions_path.exists():
            for line in self.decisions_path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    if decisions:
                        # The event stream already carries the authoritative
                        # decisions; a corrupt projection is rebuildable cache.
                        continue
                    raise DecisionError("decisions.jsonl projection is corrupt")
                if not isinstance(item, dict):
                    continue
                decisions.setdefault(str(item.get("decision_id")), item)
        ordered = list(decisions.values())
        ordered.sort(key=lambda item: (item.get("version") or 0, item.get("decision_id") or ""))
        return ordered

    def load_manifest(self) -> dict:
        return json.loads((self.run_dir / "manifest.json").read_text(encoding="utf-8"))


def _reviewed_snapshot_hash(run_dir: Path) -> str | None:
    """The reviewed ClaimSnapshot hash at decision time (F13), or None.

    Read through ``load_snapshot`` (which proves the content hash) rather than
    by reading the file directly: binding a decision to an unproven hash would
    let a tampered snapshot inherit the operator's approval. A tampered
    snapshot raises out of here — the caller must not record a decision against
    content that cannot be verified.
    """
    from ..review.claims import latest_snapshot

    snapshot = latest_snapshot(run_dir)
    return (snapshot or {}).get("snapshot_sha256") or None


def create_decision(
    context: RunContext,
    *,
    claim_id: str,
    decision_type: str,
    reason: str,
    actor_type: str = "operator",
    base_version: int | None = None,
    source_hashes: list[str] | None = None,
    expected_snapshot_sha256: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Serialize decision allocation across OS processes, then append once.

    S12/F-R14: the Web mutation lock is in-process only and the CLI takes no
    lock. Two independent processes could both read version N and append N+1 —
    a duplicate decision version. The companion lock around ``decisions.jsonl``
    makes read-idempotency-version-append one transaction; the event append
    itself keeps its own lock, acquired after this one (no lock inversion).
    """
    if decision_type not in VALID_DECISION_TYPES:
        raise DecisionError(f"invalid decision_type: {decision_type}")
    from ..runtime.locks import StreamWriteLock

    with StreamWriteLock(context.decisions_path):
        return _create_decision_locked(
            context,
            claim_id=claim_id,
            decision_type=decision_type,
            reason=reason,
            actor_type=actor_type,
            base_version=base_version,
            source_hashes=source_hashes,
            expected_snapshot_sha256=expected_snapshot_sha256,
            idempotency_key=idempotency_key,
        )


def _create_decision_locked(
    context: RunContext,
    *,
    claim_id: str,
    decision_type: str,
    reason: str,
    actor_type: str = "operator",
    base_version: int | None = None,
    source_hashes: list[str] | None = None,
    expected_snapshot_sha256: str | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """Record one operator decision; base_version guards against stale writes.

    F13: the decision binds the ClaimSnapshot it was made against. Without it a
    decision silently follows the claim ID onto DIFFERENT content — a re-review
    that rewrites the statement, amount or evidence of the same id would ship
    the operator's "accept" for text they never saw.

    Two orderings can produce that. The one handled here is the operator
    acting on a STALE VIEW: they loaded snapshot S1, the review published S2,
    and their click then lands. The server must not re-bind their acceptance to
    S2 — the request carries the hash they actually saw
    (``expected_snapshot_sha256``, 11 §3) and a mismatch is refused outright.
    A client that omits it keeps the older behaviour (bind whatever is current)
    so existing callers are unaffected, and the delivery still refuses a
    decision whose bound hash no longer matches the reviewed snapshot.

    ``idempotency_key`` (11 §3) makes a retried request return the ORIGINAL
    decision instead of appending a new version. Reusing a key for different
    content is a conflict, never a silent overwrite.
    """
    if decision_type not in VALID_DECISION_TYPES:
        raise DecisionError(f"invalid decision_type: {decision_type}")
    existing = [item for item in context.load_decisions() if item.get("claim_id") == claim_id]
    if idempotency_key:
        for item in context.load_decisions():
            if item.get("idempotency_key") != idempotency_key:
                continue
            if (item.get("claim_id") != claim_id
                    or item.get("decision_type") != decision_type
                    or item.get("reason") != reason):
                raise DecisionError(
                    "IDEMPOTENCY_CONFLICT: this idempotency_key was used for a different decision"
                )
            return item
    current_snapshot = _reviewed_snapshot_hash(context.run_dir)
    if expected_snapshot_sha256 is not None:
        if expected_snapshot_sha256 != current_snapshot:
            raise DecisionError(
                "SNAPSHOT_SUPERSEDED: the decision was made against snapshot "
                f"{(expected_snapshot_sha256 or 'none')[:12]}…, but the reviewed snapshot is "
                f"{(current_snapshot or 'none')[:12]}…; reload the claims before deciding"
            )
    previous = existing
    current = max((item.get("version") or 0) for item in previous) if previous else 0
    if base_version is not None:
        if current == base_version:
            pass  # decision is based on the current version
        elif current > base_version:
            raise DecisionError(
                f"BASE_SUPERSEDED: claim {claim_id} moved to version {current}; "
                f"the based-on version {base_version} is stale"
            )
        else:
            raise DecisionError(
                f"VERSION_CONFLICT: claim {claim_id} is at version {current}, not {base_version}"
            )
    version = current + 1
    decision = {
        "decision_id": "D" + hashlib.sha256(
            _canonical(
                {
                    "claim_id": claim_id,
                    "decision_type": decision_type,
                    "reason": reason,
                    "version": version,
                    "timestamp": _utc_now(),
                }
            ).encode("utf-8")
        ).hexdigest()[:16],
        "version": version,
        "claim_id": claim_id,
        "decision_type": decision_type,
        "actor_type": actor_type,
        "reason": reason,
        "previous_id": previous[-1]["decision_id"] if previous else None,
        "source_hashes": source_hashes or [],
        "idempotency_key": idempotency_key,
        # F13: the reviewed claim set this decision was made against — read
        # through load_snapshot so a tampered snapshot cannot be bound; a
        # tampered snapshot raises rather than being silently ignored. When the
        # caller named the snapshot they saw, this is exactly that hash (the
        # mismatch above already refused otherwise).
        "snapshot_sha256": current_snapshot,
        "timestamp": _utc_now(),
    }
    decision_sha256 = hashlib.sha256(_canonical(decision).encode("utf-8")).hexdigest()
    # Event FIRST: it is the authority and contains the full decision content.
    # The append is idempotent on decision_id; a crash after it leaves a
    # recoverable record that the projection repair below can re-materialise.
    context.append_event(
        "DECISION_RECORDED",
        {
            "decision_id": decision["decision_id"],
            "version": version,
            "claim_id": claim_id,
            "decision_type": decision_type,
            "decision": decision,
            "decision_sha256": decision_sha256,
        },
        key=f"decision:{decision['decision_id']}",
    )
    # Projection: append only once, never a second authority.
    try:
        existing_projection = {
            json.loads(line).get("decision_id")
            for line in context.decisions_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        } if context.decisions_path.exists() else set()
    except json.JSONDecodeError:
        existing_projection = set()
    if decision["decision_id"] not in existing_projection:
        with context.decisions_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(decision, sort_keys=True) + "\n")
    return decision


def current_decision_version(context: RunContext, claim_id: str) -> int:
    current = 0
    for decision in context.load_decisions():
        if decision.get("claim_id") == claim_id:
            current = decision.get("version") or 0
    return current


def create_delivery_version(
    context: RunContext,
    *,
    delivery_id: str,
    strategy: str = "winner",
    expected_version: int | None = None,
) -> dict:
    """Allocate the next delivery version under a cross-process lock.

    S23/F-R14: two independent Web/CLI processes could both read the same
    ``.versions`` list and allocate the same version, overwriting one record.
    The companion lock makes read-allocate-supersede-write one transaction.
    ``expected_version`` is the latest version the caller observed (0 for the
    first); a stale expectation is refused instead of silently jumping.
    """
    if strategy not in {"winner", "fusion"}:
        raise DeliveryError(f"invalid delivery_strategy: {strategy}")
    validate_delivery_id(delivery_id)
    from ..runtime.locks import StreamWriteLock

    with StreamWriteLock(context.deliveries_dir / ".versions"):
        return _create_delivery_version_locked(
            context,
            delivery_id=delivery_id,
            strategy=strategy,
            expected_version=expected_version,
        )


def _create_delivery_version_locked(
    context: RunContext,
    *,
    delivery_id: str,
    strategy: str = "winner",
    expected_version: int | None = None,
) -> dict:
    previous_versions_path = context.deliveries_dir / ".versions"
    known: list[dict] = []
    if previous_versions_path.exists():
        known = json.loads(previous_versions_path.read_text(encoding="utf-8"))
    known_for_delivery = [item for item in known if item.get("delivery_id") == delivery_id]
    latest = max((int(item.get("version", 0)) for item in known_for_delivery), default=0)
    # The event stream wins over a stale projection: a crash between the record
    # event and the .versions write must never hand out the same version twice.
    events_path = context.run_dir / "events.jsonl"
    if events_path.exists():
        from ..runtime.events import replay as _replay

        for record in _replay(events_path):
            if record.event.get("kind") != "DELIVERY_VERSION_CREATED":
                continue
            payload = record.event.get("payload") or {}
            if payload.get("delivery_id") == delivery_id:
                latest = max(latest, int(payload.get("version") or 0))
    if expected_version is not None:
        try:
            expected = int(expected_version)
        except (TypeError, ValueError):
            raise DeliveryError("expected_version must be an integer")
        if expected != latest:
            raise DeliveryError(
                f"DELIVERY_VERSION_CONFLICT: delivery {delivery_id} is at version {latest}, "
                f"not {expected}"
            )
    version = latest + 1
    # RC03: a DRAFT allocation does NOT supersede an already usable version.
    # The previous READY record stays current until this version actually
    # reaches READY (mark_delivery_ready), so a failed build cannot erase it.
    record = {
        "delivery_id": delivery_id,
        "version": version,
        "state": DELIVERY_STATE_DRAFT,
        "delivery_strategy": strategy,
        "created_at": _utc_now(),
    }
    record_path = context.deliveries_dir / f"{delivery_id}-v{version}.json"
    _atomic(record_path, record)
    known.append({"delivery_id": delivery_id, "version": version})
    _atomic(previous_versions_path, known)
    context.append_event(
        "DELIVERY_VERSION_CREATED",
        {
            "delivery_id": delivery_id,
            "version": version,
            "delivery_strategy": strategy,
            "artifact_path": record_path.name,
            "record_sha256": _file_sha256(record_path),
        },
        key=f"delivery-created:{delivery_id}:{version}",
    )
    return record


def _delivery_events(context: RunContext, delivery_id: str, version: int) -> list[dict]:
    events_path = context.run_dir / "events.jsonl"
    if not events_path.exists():
        return []
    from ..runtime.events import replay

    kinds = {"DELIVERY_VERSION_CREATED", "DELIVERY_READY", "DELIVERY_VERSION_SUPERSEDED"}
    result = []
    for record in replay(events_path):
        event = record.event
        if event.get("kind") not in kinds:
            continue
        payload = event.get("payload") or {}
        if payload.get("delivery_id") != delivery_id:
            continue
        if int(payload.get("version") or 0) != int(version):
            continue
        result.append({"kind": event["kind"], "seq": event["seq"], **payload})
    return result


def delivery_version_record(context: RunContext, *, delivery_id: str, version: int) -> dict | None:
    """Read the effective record, verified against its frozen events (RC03).

    The state file is small and mutable across DRAFT->READY; the AUTHORITY is
    the event stream. Each state event binds the exact record bytes by hash, so
    rewriting the JSON without the event is refused. A SUPERSEDED marker wins
    over the READY record, so a superseded version can never look current.
    """
    main_path = context.deliveries_dir / f"{delivery_id}-v{int(version)}.json"
    try:
        main = json.loads(main_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        main = None
    if main is not None and not isinstance(main, dict):
        main = None
    events = _delivery_events(context, delivery_id, int(version))
    stream_exists = (context.run_dir / "events.jsonl").exists()
    if not events:
        if main is None:
            return None
        if stream_exists:
            # A version file with no creation event is an orphan: not consumable.
            raise DeliveryError(
                f"delivery {delivery_id} v{version} has no frozen creation event"
            )
        # Legacy run without an event stream: read-only compatibility still
        # honours the supersede marker that older versions wrote.
        marker_path = context.deliveries_dir / f"{delivery_id}-v{int(version)}-superseded.json"
        if marker_path.exists():
            try:
                marker = json.loads(marker_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                marker = None
            if isinstance(marker, dict):
                return marker
        return main
    created = [item for item in events if item["kind"] == "DELIVERY_VERSION_CREATED"]
    ready = [item for item in events if item["kind"] == "DELIVERY_READY"]
    superseded = [item for item in events if item["kind"] == "DELIVERY_VERSION_SUPERSEDED"]
    if not created:
        raise DeliveryError(f"delivery {delivery_id} v{version} has no creation event")
    if superseded:
        marker_path = context.deliveries_dir / (
            f"{delivery_id}-v{int(version)}-superseded.json"
        )
        try:
            marker = json.loads(marker_path.read_text(encoding="utf-8"))
            marker_hash = _file_sha256(marker_path)
        except (OSError, json.JSONDecodeError, ValueError):
            raise DeliveryError(
                f"delivery {delivery_id} v{version} is superseded but its marker is unreadable"
            )
        if superseded[-1].get("record_sha256") != marker_hash:
            raise DeliveryError(
                f"delivery {delivery_id} v{version} superseded marker does not match its event"
            )
        return marker
    if main is None:
        raise DeliveryError(f"delivery {delivery_id} v{version} record is missing")
    expected = ready[-1].get("record_sha256") if ready else created[-1].get("record_sha256")
    if expected != _file_sha256(main_path):
        raise DeliveryError(
            f"delivery {delivery_id} v{version} record does not match its frozen event"
        )
    return main


def mark_delivery_ready(
    context: RunContext,
    *,
    delivery_id: str,
    version: int,
    artifact_hashes: dict[str, str],
    validation: dict,
) -> dict:
    """Promote a validated DRAFT to READY; only then supersede older versions.

    RC03: the artifact bytes are re-hashed before promotion; the READY record
    and its event carry the exact record hash; same-version/same-hash retries
    are idempotent, different content is refused. Older READY versions are
    superseded ONLY after this version is durably READY, so a failed build can
    never destroy the last usable delivery.
    """
    validate_delivery_id(delivery_id)
    from ..runtime.locks import StreamWriteLock

    with StreamWriteLock(context.deliveries_dir / ".versions"):
        return _mark_delivery_ready_locked(
            context,
            delivery_id=delivery_id,
            version=version,
            artifact_hashes=artifact_hashes,
            validation=validation,
        )


def _mark_delivery_ready_locked(
    context: RunContext,
    *,
    delivery_id: str,
    version: int,
    artifact_hashes: dict[str, str],
    validation: dict,
) -> dict:
    record = delivery_version_record(context, delivery_id=delivery_id, version=version)
    if record is None:
        raise DeliveryError(f"delivery version v{version} has no record")
    normalized_validation = {
        "valid": bool(validation.get("valid")),
        "problems": list(validation.get("problems") or []),
        "unresolved": list(validation.get("unresolved") or []),
    }
    if record.get("state") == DELIVERY_STATE_READY:
        if (
            record.get("artifact_hashes") == artifact_hashes
            and record.get("validation") == normalized_validation
        ):
            return record
        raise DeliveryError(
            f"delivery v{version} is already READY with different content (refused)"
        )
    if record.get("state") != DELIVERY_STATE_DRAFT:
        raise DeliveryError(
            f"delivery v{version} is {record.get('state')}, not {DELIVERY_STATE_DRAFT}"
        )
    if not normalized_validation["valid"]:
        raise DeliveryError("delivery validation is not valid; refusing READY")
    for key, relative in (
        ("json_file_sha256", context.deliveries_dir / delivery_id / f"v{version}.json"),
        ("md_file_sha256", context.deliveries_dir / delivery_id / f"v{version}.md"),
    ):
        if not relative.is_file():
            raise DeliveryError(f"delivery artifact is missing before READY: {relative.name}")
        if hashlib.sha256(relative.read_bytes()).hexdigest() != artifact_hashes.get(key):
            raise DeliveryError(
                f"delivery artifact {relative.name} does not match the validated hash"
            )
    record.update(
        state=DELIVERY_STATE_READY,
        artifact_hashes=artifact_hashes,
        validation=normalized_validation,
        ready_at=_utc_now(),
    )
    record_path = context.deliveries_dir / f"{delivery_id}-v{version}.json"
    _atomic(record_path, record)
    context.append_event(
        "DELIVERY_READY",
        {
            "delivery_id": delivery_id,
            "version": version,
            "artifact_hashes": artifact_hashes,
            "artifact_path": record_path.name,
            "record_sha256": _file_sha256(record_path),
        },
        key=f"delivery-ready:{delivery_id}:{version}",
    )
    # Now (and only now) older READY versions are superseded. Their artifacts
    # stay on disk for audit, but they can no longer be exported as current.
    known_path = context.deliveries_dir / ".versions"
    known: list[dict] = []
    if known_path.exists():
        try:
            known = json.loads(known_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            known = []
    # CR-027: the authoritative READY facts are the DELIVERY_READY events in
    # the event stream. A stale or missing .versions index must not leave
    # older READY versions exportable as current — replay the stream and
    # supersede those versions as well.
    known_ids = {
        (str(item.get("delivery_id")), int(item.get("version", 0) or 0))
        for item in known
    }
    try:
        from ..runtime.events import replay as _replay_events

        ready_records = _replay_events(context.run_dir / "events.jsonl")
    except Exception:
        ready_records = []
    for ready_record in ready_records:
        event = ready_record.event
        if event.get("kind") != "DELIVERY_READY":
            continue
        payload = event.get("payload") or {}
        if str(payload.get("delivery_id")) != str(delivery_id):
            continue
        try:
            ready_version = int(payload.get("version", 0) or 0)
        except (TypeError, ValueError):
            continue
        if ready_version >= version or (str(delivery_id), ready_version) in known_ids:
            continue
        known_ids.add((str(delivery_id), ready_version))
        known.append({"delivery_id": delivery_id, "version": ready_version})
    for item in known:
        if item.get("delivery_id") != delivery_id:
            continue
        other_version = int(item.get("version", 0))
        if other_version >= version:
            continue
        try:
            other = delivery_version_record(
                context, delivery_id=delivery_id, version=other_version
            )
        except DeliveryError:
            continue
        if other and other.get("state") == DELIVERY_STATE_READY:
            _supersede_locked(
                context,
                delivery_id=delivery_id,
                version=other_version,
                reason=f"superseded by version {version}",
            )
    return record


def _supersede_locked(
    context: RunContext, *, delivery_id: str, version: int, reason: str
) -> dict:
    marker_path = context.deliveries_dir / f"{delivery_id}-v{int(version)}-superseded.json"
    if marker_path.exists():
        try:
            existing = json.loads(marker_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            existing = None
        if isinstance(existing, dict) and existing.get("state") == DELIVERY_STATE_SUPERSEDED:
            return existing
    record = {
        "delivery_id": delivery_id,
        "version": version,
        "state": DELIVERY_STATE_SUPERSEDED,
        "superseded_reason": reason,
        "superseded_at": _utc_now(),
    }
    _atomic(marker_path, record)
    context.append_event(
        "DELIVERY_VERSION_SUPERSEDED",
        {
            "delivery_id": delivery_id,
            "version": version,
            "reason": reason,
            "artifact_path": marker_path.name,
            "record_sha256": _file_sha256(marker_path),
        },
        key=f"delivery-superseded:{delivery_id}:{version}",
    )
    return record



def supersede_delivery_version(context: RunContext, *, delivery_id: str, version: int, reason: str) -> dict:
    validate_delivery_id(delivery_id)
    from ..runtime.locks import StreamWriteLock

    with StreamWriteLock(context.deliveries_dir / ".versions"):
        return _supersede_locked(
            context, delivery_id=delivery_id, version=version, reason=reason
        )
