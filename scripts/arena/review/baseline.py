"""BB02: frozen shared baseline + JudgeReview records (spec lines 20, 23).

Exactly one BASELINE_FROZEN per run, frozen before any judge scores (Deep stage 3).
JudgeReview binds rubric/baseline/candidate hashes + order seed; scores of the
post-correction candidate version are recorded by role.
"""
from __future__ import annotations

import hashlib
import json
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


def _atomic(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    import os

    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def freeze_baseline(
    run_dir: Path,
    *,
    candidate_hash: str,
    task_hash: str = "",
    input_snapshot_hash: str = "",
    rubric_hash: str = "",
    extractor_version: str = "",
) -> dict:
    """Freeze ONE shared baseline per run (stage 3; before any judge scores).

    R05: baseline content is derived from the TASK/INPUT/RUBRIC/EXTRACTOR inputs
    only — never from candidate content. Two different candidates on identical
    inputs freeze the SAME baseline (the candidate hash is bound separately into
    each JudgeReview). Missing inputs degrade to '' (honest, never inferred from
    candidates); coverage limitations are visible in the record.
    """
    run_dir = Path(run_dir)
    baseline_dir = run_dir / "review" / "baseline"
    baseline_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    baseline_path = baseline_dir / "baseline.json"
    baseline_content = {
        "task_hash": task_hash,
        "input_snapshot_hash": input_snapshot_hash,
        "rubric_hash": rubric_hash,
        "extractor_version": extractor_version,
        # Candidate NEVER participates in the baseline hash.
    }
    baseline_hash = hashlib.sha256(
        json.dumps(baseline_content, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:32]
    if baseline_path.exists():
        existing = json.loads(baseline_path.read_text())
        if existing.get("candidate_hash") != candidate_hash:
            # Candidate tampering on the SAME run never silently re-freezes.
            raise RuntimeError("baseline already frozen for a different candidate hash (tamper guard)")
        if existing.get("baseline_hash") == baseline_hash:
            return existing
        raise RuntimeError("baseline inputs changed; a new baseline version is required (old baseline preserved)")
    baseline = {
        "baseline_hash": baseline_hash,
        "candidate_hash": candidate_hash,
        "frozen_at": _now(),
        **baseline_content,
    }
    _atomic(baseline_path, baseline)
    _append_event(
        run_dir,
        "BASELINE_FROZEN",
        {"baseline_hash": baseline["baseline_hash"], "candidate_hash": candidate_hash},
        key=f"baseline-frozen:{run_dir.name}",
    )
    return baseline


def judge_review(
    run_dir: Path,
    *,
    role: str,
    order_seed: int,
    candidate_hash: str,
    scores: dict[str, float] | None = None,
    score_source: str | None = None,
    rubric_hash: str | None = None,
    veto: bool = False,
    evidence_refs: list[str] | None = None,
    rationale: str | None = None,
    unverified_refs: list[str] | None = None,
) -> dict:
    """Record one judge's review of the (post-correction) candidate version.

    Scores are ONLY accepted together with an explicit source (deterministic
    check, real adapter response or human review; test doubles must say
    "test_fixture"). Missing scores stay None — never invented, never derived
    from call order (Phase R R04). Cited refs must already be verified against
    the frozen anchors; refs that failed verification are recorded separately
    (never silently dropped, never counted as evidence).
    """
    run_dir = Path(run_dir)
    baseline = json.loads((run_dir / "review" / "baseline" / "baseline.json").read_text())
    if scores is not None and not score_source:
        raise ValueError("scores require an explicit score_source — order is never a score")
    review = {
        "role": role,
        "rubric_hash": rubric_hash,
        "baseline_hash": baseline["baseline_hash"],
        "candidate_hash": candidate_hash,
        "order_seed": order_seed,
        "scores": scores,
        "score_source": score_source,
        "verdict": "scored" if scores is not None else "unverified",
        "veto": veto,
        "evidence_refs": evidence_refs or [],
        "rationale": rationale,
    }
    if unverified_refs:
        review["unverified_refs"] = list(unverified_refs)
    reviews_dir = run_dir / "review" / "judges"
    reviews_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = reviews_dir / f"{role}-seed{order_seed}.json"
    _atomic(path, review)
    _append_event(
        run_dir,
        "JUDGE_REVIEW_RECORDED",
        {
            "role": role,
            "order_seed": order_seed,
            "candidate_hash": candidate_hash,
            "veto": veto,
            "score_source": score_source,
            "scores_available": scores is not None,
        },
        key=f"judge-review:{run_dir.name}:{role}:{order_seed}",
    )
    return review


def _now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
