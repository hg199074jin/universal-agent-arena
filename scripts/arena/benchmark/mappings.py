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

#: The evaluation key dimensions (11 §1). A production evaluation has no
#: trial/oracle, so those fields are null there — a record with missing fields
#: must never be dressed up as a controlled evaluation.
EVALUATION_KEY_FIELDS = (
    "cohort",
    "track_id",
    "track_version",
    "trial_id",
    "arm",
    "case_id",
    "case_version",
    "oracle_version",
    "run_id",
    "attempt_id",
    "candidate_id",
    "rule_hash",
)


class MappingError(RuntimeError):
    pass


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def mappings_stream(root: Path) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root / "mappings" / "events.jsonl"


def evaluations_stream(root: Path) -> Path:
    """Evaluation completions live in their OWN stream (one stream = one file).

    Mixing ``EVALUATION_COMPLETED`` into the mappings JSONL would put two
    different ``stream_id`` values in one file, breaking the envelope invariant
    the reader relies on (the stream id is the file's identity).
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    return root / "evaluations" / "events.jsonl"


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


def evaluation_key(**fields: Any) -> dict:
    """The evaluation identity (11 §1) — every dimension, explicit.

    ``cohort`` decides which dimensions are meaningful: a production
    evaluation has no track/trial/oracle, and those fields stay null. They are
    NEVER omitted, so a record missing them cannot be mistaken for a controlled
    evaluation with a coincidentally empty key.
    """
    key = {name: fields.get(name) for name in EVALUATION_KEY_FIELDS}
    if not key["cohort"]:
        raise MappingError("an evaluation key requires a cohort")
    return key


def evaluation_key_hash(key: dict) -> str:
    """Stable hash of one evaluation key (the identity completion binds to)."""
    canonical = json.dumps(
        {name: key.get(name) for name in EVALUATION_KEY_FIELDS},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return "ev" + hashlib.sha256(canonical.encode()).hexdigest()[:24]


def complete_evaluation(
    root: Path,
    *,
    key: dict,
    oracle_points: list[str],
    confirmed_point_ids: list[str],
    confirmed_false_claim_ids: list[str],
    reviewed_point_ids: list[str] | None = None,
    pending_ids: list[str] | None = None,
    expected_claim_ids: list[str] | None = None,
    reviewed_claim_ids: list[str] | None = None,
    candidate_snapshot_hash: str | None = None,
    oracle_hash: str | None = None,
    actor: str,
    channel: str,
    reason: str,
    synthetic: bool = False,
) -> dict:
    """Declare ONE evaluation COMPLETE — the only way completeness is created.

    11 §1 is explicit: "complete 只能由明确的完成动作产生，验证该评价规定的主张/
    真值覆盖全部处理，无待核对；空候选也可显式 complete；有一条 confirmed/rejected
    不等于 complete."

    That rule is why this is an ACTION and not an inference: the previous
    aggregate decided a unit was complete because every oracle point happened to
    be adjudicated. Two things followed, both wrong — a fully reviewed
    evaluation that found NOTHING could never report recall 0 (no mapping
    existed to observe), and a partially reviewed one could report a recall that
    looked like a real measurement.

    Coverage means every oracle point was REVIEWED, not every point was FOUND.
    A reviewer who examined all 10 points and matched none is complete
    (FN=10, recall 0); one who examined 2 of 10 is not (recall unknown). The
    completion is REFUSED while anything is pending or unreviewed — "I finished"
    is not accepted as evidence that the work is finished.
    """
    root = Path(root)
    if not actor or not channel:
        raise MappingError("completion requires an actor and a channel")
    if not reason or not str(reason).strip():
        raise MappingError("completion requires a reason")
    if not key.get("cohort"):
        raise MappingError("completion requires a full evaluation key")

    oracle = {str(point) for point in oracle_points}
    confirmed_points = {str(point) for point in confirmed_point_ids}
    confirmed_false = {str(claim) for claim in confirmed_false_claim_ids}
    pending = {str(item) for item in (pending_ids or [])}
    # A point that was confirmed was necessarily reviewed; callers that omit the
    # reviewed set are taken to have reviewed exactly what they confirmed, which
    # is why such a completion only succeeds when that covers the whole oracle.
    reviewed_points = {str(item) for item in (reviewed_point_ids or [])} | confirmed_points
    reviewed_claims = {str(item) for item in (reviewed_claim_ids or [])}
    expected_claims = {str(item) for item in (expected_claim_ids or [])}

    if pending:
        raise MappingError(
            "an evaluation with pending items cannot be completed: "
            + ", ".join(sorted(pending)[:5])
        )
    unreviewed_points = sorted(oracle - reviewed_points)
    if unreviewed_points:
        raise MappingError(
            "an evaluation cannot be completed while oracle points are unreviewed: "
            + ", ".join(unreviewed_points[:5])
        )
    unreviewed = sorted(expected_claims - reviewed_claims)
    if unreviewed:
        raise MappingError(
            "an evaluation cannot be completed while expected claims are unreviewed: "
            + ", ".join(unreviewed[:5])
        )
    unconfirmed = sorted(confirmed_points - oracle)
    if unconfirmed:
        # A confirmed point outside the frozen oracle is a false positive, not a
        # true positive. It is recorded (fp accounting reads it) but it must
        # never be counted as coverage of the oracle — and a caller passing one
        # here is describing a different oracle than the one it froze.
        raise MappingError(
            "confirmed points are not in the frozen oracle: "
            + ", ".join(unconfirmed[:5])
        )
    # The completion VERIFIES its own claims against the mapping store. A caller
    # that could simply assert "O1 was confirmed" would let a completion create
    # true positives out of nothing — the score would then disagree with every
    # mapping the review actually recorded. What the store confirms FOR THIS
    # UNIT is what the completion may declare.
    #
    # The unit is the ENTIRE evaluation identity (11 §1 includes run and
    # attempt). Keying on only track/trial/candidate/oracle let a completion for
    # one production run be supported by a DIFFERENT run's confirmed mapping
    # (reproduced: run-b found P-1, run-a's completion was accepted), and let two
    # production runs collapse into one unit.
    # RC10: the unit is the FULL evaluation key, not a six-field shortcut.
    # The shorter key let a completion for one case/oracle/rule/arm be
    # satisfied by a different case's mapping, and it made the identity used
    # by completion disagree with the one aggregation later grouped by.
    unit = _unit_key_from_key(key)
    unit_rows = [
        mapping
        for mapping in _active_projection(root)
        if _unit_key_from_mapping(mapping) == unit
    ]
    unit_confirmed_points = {
        str(mapping.get("point_id"))
        for mapping in unit_rows
        if mapping.get("status") == "confirmed" and mapping.get("point_id")
    }
    unit_confirmed_false = {
        str(mapping.get("false_claim_id"))
        for mapping in unit_rows
        if mapping.get("status") == "confirmed" and mapping.get("false_claim_id")
    }
    unsupported = sorted(confirmed_points - unit_confirmed_points)
    if unsupported:
        raise MappingError(
            "the completion claims points no confirmed mapping supports: "
            + ", ".join(unsupported[:5])
        )
    unsupported_false = sorted(confirmed_false - unit_confirmed_false)
    if unsupported_false:
        raise MappingError(
            "the completion claims false claims no confirmed mapping supports: "
            + ", ".join(unsupported_false[:5])
        )
    # RC10: every ACTUAL claim must be reviewed/confirmed-false/mapped/pending.
    # A completion that names expected claims must have a mapping that actually
    # references each one it claims to have reviewed; otherwise "reviewed" is
    # just a string and an unmatched claim can vanish from the claim space.
    if expected_claims:
        unit_claim_refs: set[str] = set()
        for mapping in unit_rows:
            unit_claim_refs.update(str(item) for item in mapping.get("refs") or [])
            unit_claim_refs.update(
                str(item) for item in mapping.get("claim_group_ids") or []
            )
        undeclared = sorted(unit_claim_refs - expected_claims)
        if undeclared:
            raise MappingError(
                "mappings reference claims the completion did not declare: "
                + ", ".join(undeclared[:5])
            )
        unsupported_reviewed = sorted(reviewed_claims - unit_claim_refs)
        if unsupported_reviewed:
            raise MappingError(
                "the completion claims reviewed claims no mapping references: "
                + ", ".join(unsupported_reviewed[:5])
            )

    payload = {
        "evaluation_key": {name: key.get(name) for name in EVALUATION_KEY_FIELDS},
        "evaluation_key_hash": evaluation_key_hash(key),
        "oracle_hash": oracle_hash,
        "candidate_snapshot_hash": candidate_snapshot_hash,
        "oracle_points": sorted(oracle),
        "reviewed_point_ids": sorted(reviewed_points),
        "expected_claim_ids": sorted(expected_claims),
        "reviewed_claim_ids": sorted(reviewed_claims),
        "confirmed_point_ids": sorted(confirmed_points),
        "confirmed_false_claim_ids": sorted(confirmed_false),
        "pending_ids": [],
        "completion_actor": actor,
        "completion_channel": channel,
        "status": "complete",
        "reason": str(reason)[:300],
        "synthetic": bool(synthetic),
        "completed_at": _now(),
    }
    _append_evaluation_event(
        root,
        payload,
        key=f"evaluation-completed:{payload['evaluation_key_hash']}",
    )
    return payload


def _append_evaluation_event(root: Path, payload: dict, *, key: str) -> None:
    from ..runtime.events import append

    append(
        evaluations_stream(root),
        "EVALUATION_COMPLETED",
        payload,
        idempotency_key=key,
        stream_id="evaluations",
        run_id=str(payload.get("evaluation_key_hash") or "")[:16],
        visibility="private",
    )


def list_completed_evaluations(root: Path) -> list[dict]:
    """Active projection of completed evaluations (latest per key hash)."""
    from ..runtime.events import replay

    latest: dict[str, dict] = {}
    for record in replay(evaluations_stream(Path(root))):
        if record.payload.get("evaluation_key_hash"):
            latest[record.payload["evaluation_key_hash"]] = record.payload
    return [payload for payload in latest.values() if payload.get("status") == "complete"]


def _unit_key_from_mapping(mapping: dict) -> tuple[str, ...]:
    """The full evaluation-unit identity of one mapping (RC10).

    A mapping written before cohort was recorded is attributed by the same
    production/controlled rule the aggregation uses (a trial makes it
    controlled; a bare run is production); a record with neither stays
    ``unknown``. New records carry the field explicitly and are never mixed
    with another cohort.
    """
    cohort = str(mapping.get("cohort") or "").strip()
    if cohort not in {"production", "track"}:
        has_track = bool(str(mapping.get("track_ref") or "").strip())
        has_run = bool(str(mapping.get("run_id") or "").strip())
        cohort = "track" if has_track else ("production" if has_run else "unknown")
    return (
        cohort,
        str(mapping.get("track_ref") or ""),
        str(mapping.get("track_version") or ""),
        str(mapping.get("trial") or ""),
        str(mapping.get("arm") or ""),
        str(mapping.get("case_id") or ""),
        str(mapping.get("case_version") or ""),
        str(mapping.get("oracle_version") or ""),
        str(mapping.get("run_id") or ""),
        str(mapping.get("attempt_id") or ""),
        str(mapping.get("candidate") or ""),
        str(mapping.get("rule_hash") or ""),
    )


def _unit_key_from_key(key: dict) -> tuple[str, ...]:
    """The same tuple for a completion key (cohort is always explicit there)."""
    return tuple(str(key.get(name) or "") for name in EVALUATION_KEY_FIELDS)


def _mapping_id(
    *,
    track_ref: str,
    trial: str,
    run_id: str,
    attempt_id: str | None,
    point_id: str | None,
    false_claim_id: str | None,
    candidate: str | None = None,
    cohort: str | None = None,
    track_version: str | None = None,
    case_id: str | None = None,
    case_version: str | None = None,
    arm: str | None = None,
    rule_hash: str | None = None,
    oracle_version: str | None = None,
    claim_group_ids: list[str] | None = None,
) -> str:
    """The stable identity of one mapping claim.

    F-R06: ``candidate`` is part of the identity. Without it, two candidates in
    the same trial that both hit one oracle point produced the SAME mapping id,
    so the second propose collided with the first (``IdempotencyConflict``) and
    one candidate's work was silently lost — the "同 trial 两个候选命中同一
    point，可能冲突或覆盖" the review flagged.

    F-R08: ``run_id``/``attempt_id`` are part of it for the same reason. 11 §1
    puts both in the evaluation key, and two runs that each found the same point
    are two independent samples. Without them the second run's propose collided
    with the first and its finding could not be recorded at all (reproduced:
    run-y proposing P-1 after run-x was refused with IdempotencyConflict).
    """
    if not point_id and not false_claim_id:
        raise MappingError("a mapping must bind an oracle point_id or a false_claim_id")
    return "m" + hashlib.sha256(
        json.dumps(
            {
                # RC10: the mapping identity is the FULL evaluation key plus
                # the matched point/false id and the sorted claim groups. A
                # shorter id merged different oracle/case/rule/version units
                # and silently attributed one unit's work to another.
                "cohort": cohort,
                "track_ref": track_ref,
                "track_version": track_version,
                "trial": trial,
                "arm": arm,
                "case_id": case_id,
                "case_version": case_version,
                "oracle_version": oracle_version,
                "run_id": run_id,
                "attempt_id": attempt_id,
                "candidate": candidate,
                "rule_hash": rule_hash,
                "point_id": point_id,
                "false_claim_id": false_claim_id,
                "claim_group_ids": sorted(claim_group_ids or []),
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
    oracle_version: str | None = None,
    cohort: str | None = None,
    track_version: str | None = None,
    case_id: str | None = None,
    case_version: str | None = None,
    arm: str | None = None,
    rule_hash: str | None = None,
) -> dict:
    """Propose one mapping suggestion (status=proposed; never truth).

    ``oracle_version`` is part of the evaluation unit (11 §1). A mapping that
    does not record which oracle it was scored against cannot be attributed to
    a completion, so its unit would never match and the evaluation would look
    permanently unreviewed.
    """
    root = Path(root)
    if match_type not in {"claim", "false_claim"}:  
        raise MappingError("match_type must be claim or false_claim")
    mapping_id = _mapping_id(
        track_ref=track_ref,
        trial=trial,
        run_id=run_id,
        attempt_id=attempt_id,
        candidate=candidate,
        point_id=point_id,
        false_claim_id=false_claim_id,
        cohort=cohort,
        track_version=track_version,
        case_id=case_id,
        case_version=case_version,
        arm=arm,
        rule_hash=rule_hash,
        oracle_version=oracle_version,
        claim_group_ids=claim_group_ids,
    )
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
        "cohort": cohort,
        "track_version": track_version,
        "case_id": case_id,
        "case_version": case_version,
        "arm": arm,
        "rule_hash": rule_hash,
        "oracle_version": oracle_version,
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
