"""Phase R R10: persistent oracle-quality mappings (append-only, event-backed).

A mapping binds one evaluation fact (trial/run/attempt/candidate) to one
oracle point (point_id or false_claim_id) with a status lifecycle:

  MAPPING_PROPOSED  -> matcher suggestion; NEVER enters truth tables
  MAPPING_CONFIRMED -> human-confirmed (reviewer/channel + reviewed hash bound)
  MAPPING_REJECTED  -> refused with a reason
  MAPPING_SUPERSEDED-> a newer mapping version supersedes an older one

Rules:
- Composite mapping_id (track, trial, point) — two trials on the same point
  are two mappings, never merged.
- One oracle point may back MANY claims (multi-to-many via claim_group_ids).
- Rejection is NEVER silently attached to an arbitrary oracle point — the
  rejected mapping carries its own point_id (or none when the claim matched
  nothing).
- Holdout points never enter worker/judge contexts (holdout=True).
- History is append-only: supersede/version changes are filtered by the
  ACTIVE projection; frozen mappings are never overwritten.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

MAPPING_STREAM = "mappings"
ACTIVE_STATUSES = {"confirmed"}
ALL_STATUSES = {"proposed", "confirmed", "rejected", "superseded"}


class MappingError(RuntimeError):
    pass


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mappings_stream(root: Path) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root / "mappings" / "events.jsonl"


def _append_event(root: Path, kind: str, payload: dict, key: str) -> None:
    from ..runtime.events import append

    append(
        mappings_stream(root),
        kind,
        payload,
        idempotency_key=key,
        stream_id=MAPPING_STREAM,
        run_id=str(payload.get("mapping_id", ""))[:16],
        visibility="private",
    )


def _mapping_id(*, track_ref: str, trial: str, point_id: str | None, false_claim_id: str | None) -> str:
    if not point_id and not false_claim_id:
        raise MappingError("a mapping must bind an oracle point_id or a false_claim_id")
    return "m" + hashlib.sha256(
        json.dumps(
            {
                "track_ref": track_ref,
                "trial": trial,
                "point_id": point_id,
                "false_claim_id": false_claim_id,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]


def propose_mapping(
    root: Path,
    *,
    track_ref: str,
    trial: str,
    run_id: str,
    attempt_id: str | None = None,
    candidate: str | None = None,
    point_id: str | None = None,
    false_claim_id: str | None = None,
    claim_group_ids: list[str] | None = None,
    match_type: str = "claim",
    refs: list[str] | None = None,
    holdout: bool = False,
) -> dict:
    """Propose one mapping suggestion (status=proposed; never truth)."""
    root = Path(root)
    if match_type not in {"claim", "false_claim"}:  
        raise MappingError("match_type must be claim or false_claim")
    mapping_id = _mapping_id(track_ref=track_ref, trial=trial, point_id=point_id, false_claim_id=false_claim_id)
    if false_claim_id and point_id:
        raise MappingError("a mapping binds EITHER an oracle point OR a false claim, not both")
    payload = {
        "mapping_id": mapping_id,
        "mapping_version": 1,
        "track_ref": track_ref,
        "trial": trial,
        "run_id": run_id,
        "attempt_id": attempt_id,
        "candidate": candidate,
        "point_id": point_id,
        "false_claim_id": false_claim_id,
        "claim_group_ids": sorted(claim_group_ids or []),
        "match_type": match_type,
        "status": "proposed",
        "refs": refs or [],
        "holdout": bool(holdout),
        "proposed_at": _now(),
    }
    _append_event(
        root,
        "MAPPING_PROPOSED",
        payload,
        key=f"mapping-proposed:{mapping_id}",
    )
    return payload


def confirm_mapping(
    root: Path,
    *,
    mapping_id: str,
    reviewer: str,
    channel: str,
    reviewed_hash: str,
    reason: str,
) -> dict:
    """Human confirmation of one proposed mapping (idempotent, versioned)."""
    root = Path(root)
    if not reviewer or not channel:
        raise MappingError("confirmation requires a reviewer and channel")
    if not reviewed_hash:
        raise MappingError("confirmation requires the reviewed oracle content hash")
    existing = _lookup(root, mapping_id)
    if existing is None:
        raise MappingError(f"unknown mapping_id: {mapping_id} (must be proposed first)")
    if existing["status"] == "confirmed":
        # Idempotent re-confirmation returns the same record.
        return existing
    if existing["status"] != "proposed":
        raise MappingError(f"mapping {mapping_id} is {existing['status']}; cannot confirm")
    payload = dict(existing)
    payload.update(
        {
            "status": "confirmed",
            "mapping_version": existing["mapping_version"] + 1,
            "reviewer": reviewer,
            "channel": channel,
            "reviewed_hash": reviewed_hash,
            "confirmed_at": _now(),
            "confirm_reason": reason[:300],
        }
    )
    _append_event(
        root,
        "MAPPING_CONFIRMED",
        payload,
        key=f"mapping-confirmed:{mapping_id}",
    )
    return payload


def reject_mapping(
    root: Path,
    *,
    mapping_id: str,
    reviewer: str,
    reason: str,
) -> dict:
    """Reject one mapping — its own point binding, never an arbitrary oracle."""
    root = Path(root)
    existing = _lookup(root, mapping_id)
    if existing is None:
        raise MappingError(f"unknown mapping_id: {mapping_id}")
    if existing["status"] in {"confirmed", "rejected", "superseded"}:
        return existing  # terminal states are stable
    payload = dict(existing)
    payload.update(
        {
            "status": "rejected",
            "mapping_version": existing["mapping_version"] + 1,
            "reviewer": reviewer,
            "reject_reason": reason[:300],
            "rejected_at": _now(),
        }
    )
    _append_event(
        root,
        "MAPPING_REJECTED",
        payload,
        key=f"mapping-rejected:{mapping_id}",
    )
    return payload


def supersede_mapping(
    root: Path,
    *,
    mapping_id: str,
    reason: str,
    reviewer: str,
    channel: str,
) -> dict:
    """Mark one mapping superseded; a NEWER mapping version takes over truth."""
    root = Path(root)
    existing = _lookup(root, mapping_id)
    if existing is None:
        raise MappingError(f"unknown mapping_id: {mapping_id}")
    if existing["status"] != "confirmed":
        raise MappingError(f"only confirmed mappings can be superseded ({existing['status']})")
    payload = dict(existing)
    payload.update(
        {
            "status": "superseded",
            "mapping_version": existing["mapping_version"] + 1,
            "superseded_at": _now(),
            "supersede_reason": reason[:300],
            "reviewer": reviewer,
            "channel": channel,
        }
    )
    _append_event(
        root,
        "MAPPING_SUPERSEDED",
        payload,
        key=f"mapping-superseded:{mapping_id}",
    )
    return payload


def _active_projection(root: Path) -> list[dict]:
    """Latest payload per mapping_id (active projection)."""
    from ..runtime.events import replay

    latest: dict[str, dict] = {}
    for record in replay(mappings_stream(root)):
        payload = record.payload
        mapping_id = payload.get("mapping_id")
        if mapping_id:
            latest[mapping_id] = payload
    return list(latest.values())


def _lookup(root: Path, mapping_id: str) -> dict | None:
    """Latest state of one mapping (active projection)."""
    for payload in _active_projection(root):
        if payload.get("mapping_id") == mapping_id:
            return payload
    return None


def list_mappings(
    root: Path,
    *,
    status: str | None = None,
    trial: str | None = None,
    holdout: bool | None = None,
) -> list[dict]:
    """Active projection of mappings — ALL active statuses unless a status
    filter is given (status=None is not "confirmed only").

    R10: collapses the append-only stream to the LATEST payload per
    mapping_id first — a confirmed mapping never lingers in the pending
    table (stale lower-version payloads never resurface).
    """
    out: list[dict] = []
    for payload in _active_projection(root):
        if status is not None and payload.get("status") != status:
            continue
        if trial is not None and payload.get("trial") != trial:
            continue
        if holdout is not None and bool(payload.get("holdout")) != holdout:
            continue
        out.append(payload)
    return out


def list_pending_review(root: Path) -> list[dict]:
    """CLI/Web pending-review table: claim, suggestion, reason — never more."""
    return [
        {
            "mapping_id": payload["mapping_id"],
            "track_ref": payload.get("track_ref"),
            "trial": payload.get("trial"),
            "point_id": payload.get("point_id"),
            "claim_group_ids": payload.get("claim_group_ids", []),
            "match_type": payload.get("match_type"),
            "refs": payload.get("refs", []),
            "status": payload.get("status"),
        }
        for payload in list_mappings(root, status="proposed")
    ]
