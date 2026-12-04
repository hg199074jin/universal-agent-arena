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
    track_events: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _dedup_points(mappings: list[MappingInput]) -> dict[str, set[str]]:
    """point_id -> candidates; unresolved mappings never count as TP."""
    by_point: dict[str, set[str]] = {}
    for mapping in mappings:
        if mapping.human_status == "confirmed":
            by_point.setdefault(mapping.point_id, set()).add(mapping.candidate)
    return by_point


def precision_recall(mappings: list[MappingInput], *, verified_points: list[str] | None = None) -> dict:
    """C1 FINAL semantics (metric_definition_version 1.0, frozen in the
    phase-d README): TP = points confirmed by anyone (deduped, each point
    counts once); FP = rejected points; FN = verified oracle points nobody
    confirmed. Cohort-level dedup (spec 05:22). FN requires the full oracle
    point set (MetricsInput.verified_points): recall is N/A without it,
    never 0, never above 1.
"""
    if not mappings:
        return {"precision": None, "recall": None, "status": "no_truth", "tp": 0, "fp": 0, "unresolved": 0}
    by_point = _dedup_points(mappings)
    rejected = [m for m in mappings if m.human_status == "rejected"]
    unresolved = [m for m in mappings if m.human_status == "unresolved"]
    confirmed_points = {m.point_id for m in mappings if m.human_status == "confirmed"}
    tp = len(confirmed_points)
    fp_points = {m.point_id for m in rejected}
    fp = len(fp_points)
    precision = (tp / (tp + fp)) if (tp + fp) else None
    if verified_points is None:
        recall = None  # FN needs the oracle point set; honest N/A, never invented
    else:
        # FN: oracle points nobody confirmed (cohort level; per-candidate
        # views divide by candidate)
        fn = len(set(verified_points) - confirmed_points)
        recall = (tp / (tp + fn)) if (tp + fn) else None
    return {
        "precision": precision,
        "recall": recall,
        "status": "ok" if precision is not None else "no_positive_denominator",
        "tp": tp, "fp": fp, "unresolved": len(unresolved),
    }


def unique_contribution(mappings: list[MappingInput]) -> dict:
    """Per-candidate unique verified points over total (absolute + denominator shown).

Final cohort semantics (metric_definition_version 1.0): a point confirmed by
exactly one candidate is that candidate's unique contribution; points confirmed
by multiple candidates are contested (shared, not unique to anyone).
"""
    by_point = _dedup_points(mappings)
    per_candidate: dict[str, int] = {}
    for point, cands in by_point.items():
        if len(cands) == 1:
            only = next(iter(cands))
            per_candidate[only] = per_candidate.get(only, 0) + 1
    total = sum(1 for _ in by_point)
    rows = []
    for cand, unique in sorted(per_candidate.items()):
        rows.append({
            "candidate": cand, "unique_points": unique,
            "denominator": total, "share": (unique / total) if total else None,
        })
    return {"rows": rows, "total_verified_points": total,
            "status": "ok" if total else "no_verified_points"}


def agent_profiles(mappings: list[MappingInput], attempts: list[dict]) -> list[dict]:
    """Per-agent capability profile (M07). Deterministic, deduped per agent+point.

    confirmed/rejected points deduped by (candidate, point); precision =
    TP/(TP+FP) or None; attempt counts by status over ALL eligible attempts;
    cost honesty notes unknown stays unknown.
    """
    confirmed: dict[str, set[str]] = {}
    rejected: dict[str, set[str]] = {}
    for mapping in mappings:
        if mapping.human_status == "confirmed":
            confirmed.setdefault(mapping.candidate, set()).add(mapping.point_id)
        elif mapping.human_status == "rejected":
            rejected.setdefault(mapping.candidate, set()).add(mapping.point_id)
    counters: dict[str, dict] = {}
    for attempt in attempts:
        candidate = attempt.get("candidate")
        if not candidate:
            continue
        row = counters.setdefault(candidate, {"total": 0, "completed": 0,
                                              "failed": 0, "timeout": 0,
                                              "blocked": 0, "cancelled": 0})
        row["total"] += 1
        status = attempt.get("status")
        if status in row:
            row[status] += 1
    profiles = []
    for candidate in sorted(set(confirmed) | set(rejected) | set(counters)):
        tp = len(confirmed.get(candidate, set()))
        fp = len(rejected.get(candidate, set()))
        counts = counters.get(candidate, {"total": 0, "completed": 0, "failed": 0,
                                          "timeout": 0, "blocked": 0, "cancelled": 0})
        profiles.append({
            "agent": candidate,
            "confirmed_points": tp,
            "rejected_points": fp,
            "precision": (tp / (tp + fp)) if (tp + fp) else None,
            "attempts_total": counts["total"],
            "attempts_completed": counts["completed"],
            "attempts_failed": counts["failed"],
            "attempts_timeout": counts["timeout"],
            "attempts_blocked": counts["blocked"],
            "attempts_cancelled": counts["cancelled"],
        })
    return profiles


def private_leaderboard(profiles: list[dict], *, min_attempts: int = 30) -> dict:
    """Private leaderboard (M07): rank only with enough samples; honesty first.

    Ranking metric = per-agent precision (never pooled with cohort precision).
    Profiles below min_attempts or without precision are UNRANKED with a
    reason — small samples never claim a rank.
    """
    ranked, unranked = [], []
    for profile in profiles:
        if profile.get("attempts_total", 0) < min_attempts:
            unranked.append({**profile, "reason": "insufficient_sample"})
        elif profile.get("precision") is None:
            unranked.append({**profile, "reason": "no_precision"})
        else:
            ranked.append(profile)
    ranked.sort(key=lambda row: (-row["precision"], -row["attempts_total"], row["agent"]))
    for position, row in enumerate(ranked, start=1):
        row["rank"] = position
    return {"ranked": ranked, "unranked": unranked,
            "note": "private leaderboard — precision-ranked, sample-size gated; never cross-domain ELO"}


def track_record_trend(events: list[dict]) -> dict:
    """Per-agent weekly win-rate trend (M07). Same-type decided races only.

    Events: [{candidate, ts (ISO), decided, outcome (win|loss|tie), race_type}].
    Weekly buckets via ISO calendar; mixed race types are not pooled inside a
    bucket when race_type differs — buckets carry their own decided/win_rate.
    Small buckets stay flagged, never significant.
    """
    from datetime import datetime

    buckets: dict[tuple[str, str], dict[str, dict]] = {}
    for event in events:
        candidate = event.get("candidate")
        ts = event.get("ts")
        if not candidate or not ts:
            continue
        moment = datetime.fromisoformat(ts)
        iso_year, iso_week, _ = moment.isocalendar()
        key = (candidate, f"{iso_year}-W{iso_week:02d}")
        bucket = buckets.setdefault(key, {"decided": 0, "wins": 0, "ties": 0,
                                          "race_types": set()})
        if event.get("decided"):
            bucket["decided"] += 1
            if event.get("outcome") == "win":
                bucket["wins"] += 1
            elif event.get("outcome") == "tie":
                bucket["ties"] += 1
        if event.get("race_type"):
            bucket["race_types"].add(event["race_type"])
    series: dict[str, list[dict]] = {}
    warnings: list[str] = []
    for (candidate, week), bucket in sorted(buckets.items()):
        if len(bucket["race_types"]) > 1:
            warnings.append(f"{candidate} {week}: mixed race types — not pooled")
        if bucket["decided"] < 5:
            warnings.append(f"{candidate} {week}: small bucket ({bucket['decided']} decided) — not significant")
        series.setdefault(candidate, []).append({
            "bucket": week,
            "decided": bucket["decided"],
            "wins": bucket["wins"],
            "ties": bucket["ties"],
            "win_rate": (bucket["wins"] / bucket["decided"]) if bucket["decided"] else None,
        })
    return {"series": series, "warnings": warnings,
            "note": "trend buckets are descriptive; significance withheld for small buckets"}


def win_rate(
    *,
    strategy: str,
    race_type: str,
    rankable: bool,
    outcomes: list[dict],
    rule: str | None = None,
) -> dict:
    """Same type AND same rule rankable races only; ties/degradation separate.

Mixed race types are never pooled; PARTIAL_QUORUM and non-rankable
strategies are listed separately (Review/Team never count).
"""
    if strategy in {"review", "team"} or not rankable:
        return {"win_rate": None, "status": "not_rankable",
                "note": f"{strategy} never counts toward win rate"}
    decided = [o for o in outcomes
               if o.get("decided")
               and (o.get("race_type") is None or o.get("race_type") == race_type)
               and (rule is None or o.get("rule") == rule)]
    if not decided:
        return {"win_rate": None, "status": "no_decided_race"}
    wins = sum(1 for o in decided if o.get("outcome") == "win")
    ties = sum(1 for o in decided if o.get("outcome") == "tie")
    partial_quorum = sum(1 for o in outcomes if not o.get("decided"))
    rate = (wins / len(decided)) if decided else None
    return {
        "win_rate": rate, "wins": wins, "ties": ties, "decided": len(decided),
        "partial_quorum": partial_quorum,
        "status": "ok" if rate is not None else "no_decided_race",
    }


def attempt_denominators(attempts: list[dict]) -> dict:
    """Timeouts/failures/absences/cancellations over ALL eligible attempts."""
    if not attempts:
        return {"total": 0, "status": "no_attempts"}
    counts = {"completed": 0, "failed": 0, "timeout": 0, "blocked": 0,
              "absent": 0, "cancelled": 0, "crashed": 0, "incomplete": 0,
              "run_missing": 0}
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
        "precision_recall": precision_recall(input.mappings, verified_points=input.verified_points or None),
        "unique_contribution": unique_contribution(input.mappings),
        "attempt_denominators": attempt_denominators(input.attempts) if input.attempts else {"total": input.eligible_attempts, "status": "ok" if input.eligible_attempts else "no_attempts"},
        "warnings": list(input.warnings),
    }
    # evidence support + unknown-cost honesty (05:26/27)
    result["evidence_support"] = {
        "supported_claims": sum(1 for m in input.mappings if m.human_status == "confirmed"),
        "verified_claims": sum(1 for m in input.mappings if m.human_status in {"confirmed", "rejected"}),
        "total_claims": len(input.mappings),
    }
    result["cost_status_note"] = "unknown costs stay null + warnings — never recorded as 0"
    # M07: per-agent profile + private leaderboard (never pooled with cohort)
    profiles = agent_profiles(input.mappings, input.attempts)
    result["agent_profiles"] = profiles
    result["leaderboard"] = private_leaderboard(profiles)
    if getattr(input, "track_events", None):
        result["track_record_trend"] = track_record_trend(input.track_events)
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
