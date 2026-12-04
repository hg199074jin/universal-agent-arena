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
        raise RuntimeError(f"dispute {dispute_id} already recorded")
    path.write_text(json.dumps(dispute, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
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
    version: int,
    resolution: str = "unresolved",
    reason: str | None = None,
    evidence_refs: list[str] | None = None,
) -> dict:
    """Record one arbitration verdict for a dispute (append-only, versioned).

    R08: a verdict must be an explicit accepted/rejected/amended/unresolved
    with a reason — "adjudicated" without evidence is never fabricated; an
    absent real chief adjudication records unresolved with the missing-evidence
    reason. When the chief cites anchors they are bound INTO the verdict hash
    (a verdict is inseparable from the evidence that decided it).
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
    record = {
        **bound,
        "arbitration_hash": hashlib.sha256(
            json.dumps(bound, sort_keys=True).encode()
        ).hexdigest()[:32],
    }
    arbitration_dir = run_dir / "review" / "arbitration"
    arbitration_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = arbitration_dir / f"{dispute_id}-v{version}.json"
    # R08: version artifacts are IMMUTABLE — a re-recorded version never
    # overwrites the frozen previous record (fail-closed).
    if path.exists():
        raise ValueError(f"arbitration version {version} already recorded (immutable)")
    _append_event(
        run_dir,
        "ARBITRATION_RECORDED",
        {"dispute_id": dispute_id, "version": version, "resolution": resolution},
        key=f"arbitration:{run_dir.name}:{dispute_id}:{version}",
    )
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return record
