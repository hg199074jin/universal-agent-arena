"""BB02: dispute clustering and versioned arbitration (spec lines 20, 23).

Disputes carry positions + challenges + materiality; unresolved ones keep an
explicit unresolved_reason. Arbitration is append-only and versioned: original
hashes never change (BB-T07).
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any


def _append_event(run_dir: Path, kind: str, payload: dict, key: str, visibility: str = "private") -> None:
    from ..runtime.events import append

    stream = run_dir / "events.jsonl"
    append(
        stream,
        kind,
        payload,
        idempotency_key=key,
        stream_id=run_dir.name,
        run_id=run_dir.name,
        visibility=visibility,
    )


def record_dispute(
    run_dir: Path,
    *,
    group_ids: list[str],
    positions: list[str],
    materiality: str = "normal",
    challenges: list[str] | None = None,
) -> dict:
    """Cluster one dispute (deterministic when positions/anchors are given)."""
    run_dir = Path(run_dir)
    disputes_dir = run_dir / "review" / "disputes"
    disputes_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    dispute_id = "d" + hashlib.sha256(
        json.dumps(
            {"group_ids": sorted(group_ids), "positions": positions, "materiality": materiality},
            sort_keys=True,
        ).encode()
    ).hexdigest()[:16]
    dispute = {
        "dispute_id": dispute_id,
        "group_ids": sorted(set(group_ids)),
        "positions": positions,
        "materiality": materiality,
        "challenges": challenges or [],
        "resolution": "unresolved",
        "unresolved_reason": None,
    }
    path = disputes_dir / f"{dispute_id}.json"
    if path.exists():
        # Idempotent by CONTENT: the id is a hash of (groups, positions,
        # materiality), so an existing file with that id IS this dispute. A
        # resumed/repeated Deep pass must reuse the frozen record rather than
        # crash — but a record whose stored content disagrees with the id is
        # tampered and still refused.
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"dispute {dispute_id} exists but is unreadable")
        if not isinstance(existing, dict) or existing.get("dispute_id") != dispute_id:
            raise RuntimeError(f"dispute {dispute_id} exists with mismatched content")
        if sorted(existing.get("positions") or []) != sorted(positions):
            raise RuntimeError(f"dispute {dispute_id} exists with different positions")
        return existing
    path.write_text(json.dumps(dispute, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    _append_event(
        run_dir,
        "DISPUTE_RECORDED",
        {"dispute_id": dispute_id, "group_ids": dispute["group_ids"]},
        key=f"dispute:{dispute_id}",
    )
    return dispute


def arbitrate(
    run_dir: Path,
    *,
    dispute_id: str,
    version: int | None = None,
    resolution: str = "unresolved",
    reason: str | None = None,
    evidence_refs: list[str] | None = None,
    claim_ids: list[str] | None = None,
    snapshot_sha256: str | None = None,
) -> dict:
    """Record one arbitration verdict for a dispute (append-only, versioned).

    R08: a verdict must be an explicit accepted/rejected/amended/unresolved
    with a reason — "adjudicated" without evidence is never fabricated; an
    absent real chief adjudication records unresolved with the missing-evidence
    reason. When the chief cites anchors they are bound INTO the verdict hash
    (a verdict is inseparable from the evidence that decided it).

    F8: the verdict also records WHICH claims it governs and which snapshot it
    was decided against. Without ``claim_ids`` no downstream consumer can tell
    that a ``rejected`` verdict retires a specific claim ("拒绝项不得复活"),
    and without ``snapshot_sha256`` a verdict could be applied to a later
    snapshot the chief never saw.

    ``version=None`` appends the NEXT version (a re-reviewed run records a new
    verdict instead of colliding with the frozen one). An explicit version is
    honoured and immutable: re-recording it is refused unless the verdict is
    byte-identical, in which case the frozen record is returned.
    """
    if resolution not in {"accepted", "rejected", "amended", "unresolved"}:
        raise ValueError(
            f"resolution must be accepted/rejected/amended/unresolved, got {resolution!r}"
        )
    if not reason or not str(reason).strip():
        raise ValueError("arbitration requires a reason — no evidence-free verdicts")
    run_dir = Path(run_dir)
    bound: dict = {
        "dispute_id": dispute_id,
        "version": version,
        "resolution": resolution,
        "reason": reason,
    }
    if evidence_refs is not None:
        bound["evidence_refs"] = sorted(evidence_refs)
    if claim_ids is not None:
        bound["claim_ids"] = sorted(str(item) for item in claim_ids if isinstance(item, str))
    if snapshot_sha256:
        bound["snapshot_sha256"] = str(snapshot_sha256)
    arbitration_dir = run_dir / "review" / "arbitration"
    arbitration_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    if version is None:
        known = [
            int(path.stem.rsplit("-v", 1)[1])
            for path in arbitration_dir.glob(f"{dispute_id}-v*.json")
            if path.stem.rsplit("-v", 1)[-1].isdigit()
        ]
        latest = arbitration_dir / f"{dispute_id}-v{max(known)}.json" if known else None
        if known and latest is not None and latest.exists():
            # The identical verdict is already the newest record: reuse it
            # rather than writing a duplicate version of the same decision.
            try:
                existing = json.loads(latest.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                existing = None
            # CR-027: the idempotency candidate must be the verdict AS THE
            # LATEST RECORD SAW IT — same version (max(known)) — not the next
            # version this call allocates. Comparing after the bump made the
            # hashes permanently unequal, so every identical re-verdict wrote
            # a duplicate version instead of reusing the frozen record.
            candidate = {**bound, "version": max(known)}
            candidate_hash = hashlib.sha256(json.dumps(candidate, sort_keys=True).encode()).hexdigest()[:32]
            if isinstance(existing, dict) and existing.get("arbitration_hash") == candidate_hash:
                return existing
        version = (max(known) + 1) if known else 1
        bound["version"] = version
    record = {
        **bound,
        "arbitration_hash": hashlib.sha256(
            json.dumps(bound, sort_keys=True).encode()
        ).hexdigest()[:32],
    }
    path = arbitration_dir / f"{dispute_id}-v{version}.json"
    # R08: version artifacts are IMMUTABLE — a re-recorded version never
    # overwrites the frozen previous record (fail-closed). A resumed pass that
    # produces the IDENTICAL verdict reuses the frozen record instead of
    # crashing; any difference is refused.
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise ValueError(f"arbitration version {version} exists but is unreadable")
        if isinstance(existing, dict) and existing.get("arbitration_hash") == record["arbitration_hash"]:
            return existing
        raise ValueError(f"arbitration version {version} already recorded (immutable)")
    _append_event(
        run_dir,
        "ARBITRATION_RECORDED",
        {"dispute_id": dispute_id, "version": version, "resolution": resolution},
        key=f"arbitration:{run_dir.name}:{dispute_id}:{version}",
    )
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return record


def rejected_claim_ids(run_dir: Path, *, snapshot_sha256: str | None = None) -> set[str]:
    """Claim ids a chief verdict has RETIRED ("拒绝项不得复活").

    Only the NEWEST version of each dispute counts — a re-reviewed run records a
    new verdict, and an earlier one is history. A verdict is honoured only when
    it was decided against the snapshot now being delivered (when both hashes
    are known), so a verdict can never be applied to a claim set the chief never
    saw.
    """
    arbitration_dir = Path(run_dir) / "review" / "arbitration"
    if not arbitration_dir.exists():
        return set()
    newest: dict[str, tuple[int, dict]] = {}
    for path in sorted(arbitration_dir.glob("*-v*.json")):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(record, dict):
            continue
        dispute_id = record.get("dispute_id")
        version = record.get("version")
        if not isinstance(dispute_id, str) or not isinstance(version, int):
            continue
        current = newest.get(dispute_id)
        if current is None or version > current[0]:
            newest[dispute_id] = (version, record)
    retired: set[str] = set()
    for _, record in newest.values():
        if record.get("resolution") != "rejected":
            continue
        recorded_snapshot = record.get("snapshot_sha256")
        if snapshot_sha256 and recorded_snapshot and recorded_snapshot != snapshot_sha256:
            continue
        for claim_id in record.get("claim_ids") or []:
            if isinstance(claim_id, str):
                retired.add(claim_id)
    return retired
