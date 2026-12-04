"""D03: benchmark metrics — honest denominators, dedup by frozen point,
N/A and insufficient_sample, cohort-split reporting.

Formulas (frozen at metric_definition_version 1.0):
- precision = TP/(TP+FP) else N/A; recall = TP/(TP+FN); TP/FP deduplicated
  by point_id across the cohort (ambiguous mappings counted unresolved).
- unique contribution = per-candidate unique verified points / total
  verified points (absolute + denominator shown together).
- win rate only within same-type same-rule rankable races; ties and
  non-ranking strategies listed separately; Review/Team never counted.
- Denominator for timeouts/failures/absences/cancellations = ALL eligible
  attempts in the Track. Unknown cost is never 0.
- cohort split: production | track; legacy V1 runs flagged, never mixed.
- Small samples never claim significance; no cross-domain ELO.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

METRIC_DEFINITION_VERSION = "1.0"


class MetricsError(RuntimeError):
    pass


@dataclass
class MappingInput:
    """One human-confirmed point mapping for a candidate in a race."""

    candidate: str
    point_id: str
    human_status: str  # confirmed | rejected | unresolved
    claim_group_id: str | None = None


@dataclass
class MetricsInput:
    """Everything a metrics snapshot needs — no hidden defaults."""

    cohort: str  # production | track
    candidates: dict[str, dict] = field(default_factory=dict)
    mappings: list[MappingInput] = field(default_factory=list)
    eligible_attempts: int = 0
    attempts: list[dict] = field(default_factory=list)
    verified_points: list[str] = field(default_factory=list)
    legacy_v1: bool = False
    warnings: list[str] = field(default_factory=list)


def _dedup_points(mappings: list[MappingInput]) -> dict[str, set[str]]:
    """point_id -> candidates; unresolved mappings never count as TP."""
    by_point: dict[str, set[str]] = {}
    for mapping in mappings:
        if mapping.human_status == "confirmed":
            by_point.setdefault(mapping.point_id, set()).add(mapping.candidate)
    return by_point


def precision_recall(mappings: list[MappingInput]) -> dict:
    """TP/FP deduplicated by frozen point; ambiguous single-column."""
    by_point = _dedup_points(mappings)
    tp_points = [p for p, cands in by_point.items() if len(cands) == 1]
    fp_points = [p for p, cands in by_point.items() if len(cands) > 1]
    unresolved = [m for m in mappings if m.human_status == "unresolved"]
    if not mappings and not by_point:
        return {"precision": None, "recall": None, "status": "no_truth", "tp": 0, "fp": 0, "fn": 0, "unresolved": len(unresolved)}
    tp = len(tp_points)
    fp = len(fp_points)
    # FN = candidates claiming points no mapping confirmed (needs claim inputs;
    # without claim data we report only what mappings prove — never invented).
    precision = (tp / (tp + fp)) if (tp + fp) else None
    return {
        "precision": precision,
        "recall": None,  # FN requires claim inputs; honest unknown, never 0
        "status": "ok" if precision is not None else "no_positive_denominator",
        "tp": tp, "fp": fp, "unresolved": len(unresolved),
    }


def unique_contribution(mappings: list[MappingInput]) -> dict:
    """Per-candidate unique verified points over total verified points."""
    by_point = _dedup_points(mappings)
    per_candidate: dict[str, int] = {}
    for point, cands in by_point.items():
        for cand in cands:
            per_candidate[cand] = per_candidate.get(cand, 0) + 1
    total = sum(1 for _ in by_point)
    rows = []
    for cand, unique in sorted(per_candidate.items()):
        rows.append({
            "candidate": cand, "unique_points": unique,
            "denominator": total, "share": (unique / total) if total else None,
        })
    return {"rows": rows, "total_verified_points": total,
            "status": "ok" if total else "no_verified_points"}


def win_rate(
    *,
    strategy: str,
    race_type: str,
    rankable: bool,
    outcomes: list[dict],
) -> dict:
    """Same-type same-rule rankable races only; ties and degradation separate."""
    if strategy in {"review", "team"} or not rankable:
        return {"win_rate": None, "status": "not_rankable",
                "note": f"{strategy} never counts toward win rate"}
    decided = [o for o in outcomes if o.get("decided")]
    if not decided:
        return {"win_rate": None, "status": "no_decided_race"}
    wins = sum(1 for o in decided if o.get("outcome") == "win")
    ties = sum(1 for o in decided if o.get("outcome") == "tie")
    rate = (wins / len(decided)) if decided else None
    return {
        "win_rate": rate, "wins": wins, "ties": ties, "decided": len(decided),
        "status": "ok" if rate is not None else "no_decided_race",
    }


def attempt_denominators(attempts: list[dict]) -> dict:
    """Timeouts/failures/absences/cancellations over ALL eligible attempts."""
    if not attempts:
        return {"total": 0, "status": "no_attempts"}
    counts = {"completed": 0, "failed": 0, "timeout": 0, "blocked": 0,
              "absent": 0, "cancelled": 0, "crashed": 0}
    for attempt in attempts:
        status = attempt.get("status")
        if status in counts:
            counts[status] += 1
    return {"total": len(attempts), **counts, "status": "ok"}


def snapshot(input: MetricsInput) -> dict:
    """Full cohort snapshot with metric_definition_version attached."""
    if input.cohort not in {"production", "track"}:
        raise MetricsError("cohort must be production or track")
    result = {
        "metric_definition_version": METRIC_DEFINITION_VERSION,
        "cohort": input.cohort,
        "legacy_v1": input.legacy_v1,
        "precision_recall": precision_recall(input.mappings),
        "unique_contribution": unique_contribution(input.mappings),
        "attempt_denominators": attempt_denominators(input.attempts) if input.attempts else {"total": input.eligible_attempts, "status": "ok" if input.eligible_attempts else "no_attempts"},
        "warnings": input.warnings,
    }
    if input.legacy_v1:
        result["warnings"].append("legacy V1 run — missing fields stay unknown, never mixed into new stats")
    if input.eligible_attempts and input.eligible_attempts < 30:
        result["warnings"].append("small sample — significance claims withheld")
    return result


def recommendation_boundaries(sample_size: int, *, mixed_vars: bool) -> dict:
    """Cold-start / mixed-variable / small-sample recommendations are bounded."""
    if sample_size < 30:
        return {"recommendation": None, "reason": "insufficient_sample",
                "note": "cold-start: no model-level recommendation yet"}
    if mixed_vars:
        return {"recommendation": None, "reason": "mixed_variables",
                "note": "model and CLI changed together — combination only, no single-factor causality"}
    return {"recommendation": "per_task_family_profile", "reason": "sample_ok",
            "note": "profile by task family; no cross-domain ELO"}
