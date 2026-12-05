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
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    import os

    os.chmod(tmp, 0o600)
    import os

    os.replace(tmp, path)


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
        if not self.decisions_path.exists():
            return []
        decisions = []
        for line in self.decisions_path.read_text().splitlines():
            if line.strip():
                decisions.append(json.loads(line))
        decisions.sort(key=lambda item: (item.get("version") or 0, item.get("decision_id") or ""))
        return decisions

    def load_manifest(self) -> dict:
        return json.loads((self.run_dir / "manifest.json").read_text())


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
    with context.decisions_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(decision, sort_keys=True) + "\n")
    context.append_event(
        "DECISION_RECORDED",
        {
            "decision_id": decision["decision_id"],
            "version": version,
            "claim_id": claim_id,
            "decision_type": decision_type,
        },
        key=f"decision:{decision['decision_id']}",
    )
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
        known = json.loads(previous_versions_path.read_text())
    known_for_delivery = [item for item in known if item.get("delivery_id") == delivery_id]
    latest = max((int(item.get("version", 0)) for item in known_for_delivery), default=0)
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
    # A new version invalidates prior approvals: supersede every earlier
    # version of this delivery (old artifacts are kept, never mutated).
    for item in known_for_delivery:
        if int(item.get("version", 0)) >= version:
            continue
        already = context.deliveries_dir / f"{delivery_id}-v{int(item['version'])}-superseded.json"
        if not already.exists():
            supersede_delivery_version(
                context,
                delivery_id=delivery_id,
                version=int(item["version"]),
                reason=f"superseded by version {version}",
            )
    record = {
        "delivery_id": delivery_id,
        "version": version,
        "state": DELIVERY_STATE_DRAFT,
        "delivery_strategy": strategy,
        "created_at": _utc_now(),
    }
    _atomic(context.deliveries_dir / f"{delivery_id}-v{version}.json", record)
    known.append({"delivery_id": delivery_id, "version": version})
    _atomic(previous_versions_path, known)
    context.append_event(
        "DELIVERY_VERSION_CREATED",
        {"delivery_id": delivery_id, "version": version, "delivery_strategy": strategy},
        key=f"delivery-created:{delivery_id}:{version}",
    )
    return record


def delivery_version_record(context: RunContext, *, delivery_id: str, version: int) -> dict | None:
    path = context.deliveries_dir / f"{delivery_id}-v{int(version)}.json"
    try:
        record = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return record if isinstance(record, dict) else None


def mark_delivery_ready(
    context: RunContext,
    *,
    delivery_id: str,
    version: int,
    artifact_hashes: dict[str, str],
    validation: dict,
) -> dict:
    """Promote a validated DRAFT to READY with its artifact hashes.

    Only a version whose document validated AND whose written files hash to the
    recorded values may become downloadable (10 §5). DRAFT never downloads.
    """
    validate_delivery_id(delivery_id)
    record = delivery_version_record(context, delivery_id=delivery_id, version=version)
    if record is None:
        raise DeliveryError(f"delivery version v{version} has no record")
    if record.get("state") != DELIVERY_STATE_DRAFT:
        raise DeliveryError(
            f"delivery v{version} is {record.get('state')}, not {DELIVERY_STATE_DRAFT}"
        )
    record.update(
        state=DELIVERY_STATE_READY,
        artifact_hashes=artifact_hashes,
        validation={
            "valid": bool(validation.get("valid")),
            "problems": list(validation.get("problems") or []),
            "unresolved": list(validation.get("unresolved") or []),
        },
        ready_at=_utc_now(),
    )
    _atomic(context.deliveries_dir / f"{delivery_id}-v{version}.json", record)
    context.append_event(
        "DELIVERY_READY",
        {
            "delivery_id": delivery_id,
            "version": version,
            "artifact_hashes": artifact_hashes,
        },
        key=f"delivery-ready:{delivery_id}:{version}",
    )
    return record


def supersede_delivery_version(context: RunContext, *, delivery_id: str, version: int, reason: str) -> dict:
    validate_delivery_id(delivery_id)
    record = {
        "delivery_id": delivery_id,
        "version": version,
        "state": DELIVERY_STATE_SUPERSEDED,
        "superseded_reason": reason,
        "superseded_at": _utc_now(),
    }
    _atomic(context.deliveries_dir / f"{delivery_id}-v{version}-superseded.json", record)
    context.append_event(
        "DELIVERY_VERSION_SUPERSEDED",
        {"delivery_id": delivery_id, "version": version, "reason": reason},
        key=f"delivery-superseded:{delivery_id}:{version}",
    )
    return record
