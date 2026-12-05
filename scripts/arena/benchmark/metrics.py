"""Benchmark metric primitives — ONE definition, no second score model.

S17: this module used to carry its own 1.0 aggregation (``MetricsInput`` +
``snapshot``: TP deduplicated globally by point, FP = every rejected point,
profiles/trend computed from caller-passed lists). That was a second, competing
business implementation next to ``aggregation.evaluate`` — the exact "两个不同
业务实现" the contract forbids, and its formulas contradicted S15 (per-evaluation
units; FP = confirmed false claims only). The scoring authority is now
``aggregation.evaluate``; what remains here are the primitives it (and only it)
uses, so a formula cannot drift between surfaces.

- unique contribution: a point verified by exactly one candidate is that
  candidate's unique contribution; shared points are contested, not unique.
- win rate: same race type AND same rule, formally decided races only; Review/
  Team never rank; ties stay separate and fixed into the rate.
- attempt denominators: failures/timeouts/absences stay in the denominator.
- recommendation boundaries: small samples and mixed variables never recommend.
- METRIC_DEFINITION_VERSION lives here (no imports) so aggregation can import
  it: one constant, one version, every surface.
"""
from __future__ import annotations

from dataclasses import dataclass

#: 1.2: S17 added real profiles/leaderboard/trends and made the win-rate gate
#: depend on EVALUABLE SAMPLES instead of launch counts. The TP/FP/recall
#: formulas did not change, but the payload and the comparability rules did, so
#: a 1.1 report and a 1.2 report are not interchangeable.
METRIC_DEFINITION_VERSION = "1.3"

#: A rank needs real evaluated samples, not launches: "30 启动 1 有效" is not a
#: sample of 30. The threshold is on complete evaluations per profile.
MIN_EVALUABLE_SAMPLES = 30

#: Strategies that can produce a formal ranking. Direct (single-candidate) and
#: Review/Team runs are never ranked; Hybrid may only rank inside its own
#: subgroup, which the comparison key already enforces.
RANKABLE_STRATEGIES = {"race", "hybrid"}


@dataclass
class MappingInput:
    """One human-CONFIRMED point mapping for a candidate in one evaluation."""

    candidate: str
    point_id: str
    human_status: str  # confirmed | rejected | unresolved
    claim_group_id: str | None = None


def unique_contribution(mappings: list[MappingInput]) -> dict:
    """Per-candidate unique confirmed points over the shared total.

    A point confirmed by exactly one candidate is that candidate's unique
    contribution; points confirmed by multiple candidates are contested (shared,
    not unique to anyone). The denominator travels with the absolute number so a
    "share" can never be read without its base.
    """
    by_point: dict[str, set[str]] = {}
    for mapping in mappings:
        if mapping.human_status == "confirmed":
            by_point.setdefault(mapping.point_id, set()).add(mapping.candidate)
    per_candidate: dict[str, int] = {}
    for point, candidates in by_point.items():
        if len(candidates) == 1:
            only = next(iter(candidates))
            per_candidate[only] = per_candidate.get(only, 0) + 1
    total = sum(1 for _ in by_point)
    rows = []
    for candidate, unique in sorted(per_candidate.items()):
        rows.append({
            "candidate": candidate,
            "unique_points": unique,
            "denominator": total,
            "share": (unique / total) if total else None,
        })
    return {
        "rows": rows,
        "total_verified_points": total,
        "status": "ok" if total else "no_verified_points",
    }


def win_rate(
    *,
    strategy: str,
    race_type: str,
    rankable: bool,
    outcomes: list[dict],
    rule: str | None = None,
) -> dict:
    """Formal win rate for one candidate inside one comparable race group.

    Only same race type AND same rule, formally decided races count. A run whose
    quorum did not allow ranking (``rankable`` False) or a Review/Team/Hybrid
    run outside its subgroup is listed separately instead of being folded in.
    Fixed tie rule: ties are reported and stay in the denominator; the rate is
    wins / decided — never wins / (decided - ties), which would inflate it.
    """
    if strategy not in RANKABLE_STRATEGIES or not rankable:
        return {
            "win_rate": None,
            "wins": 0,
            "ties": 0,
            "decided": 0,
            "partial_quorum": sum(1 for outcome in outcomes if not outcome.get("decided")),
            "status": "not_rankable",
            "note": f"{strategy} never counts toward a formal win rate"
            if strategy not in RANKABLE_STRATEGIES
            else "quorum did not allow ranking",
        }
    decided = [
        outcome
        for outcome in outcomes
        if outcome.get("decided")
        and (outcome.get("race_type") is None or outcome.get("race_type") == race_type)
        and (rule is None or outcome.get("rule") == rule)
    ]
    if not decided:
        return {
            "win_rate": None,
            "wins": 0,
            "ties": 0,
            "decided": 0,
            "partial_quorum": sum(1 for outcome in outcomes if not outcome.get("decided")),
            "status": "no_decided_race",
            "note": "no formally decided race",
        }
    wins = sum(1 for outcome in decided if outcome.get("outcome") == "win")
    ties = sum(1 for outcome in decided if outcome.get("outcome") == "tie")
    partial_quorum = sum(1 for outcome in outcomes if not outcome.get("decided"))
    rate = wins / len(decided)
    return {
        "win_rate": rate,
        "wins": wins,
        "ties": ties,
        "decided": len(decided),
        "partial_quorum": partial_quorum,
        "status": "ok",
    }


def attempt_denominators(attempts: list[dict]) -> dict:
    """Timeouts/failures/absences/cancellations over ALL eligible attempts."""
    if not attempts:
        return {"total": 0, "status": "no_attempts"}
    counts = {
        "completed": 0, "failed": 0, "timeout": 0, "blocked": 0,
        "absent": 0, "cancelled": 0, "crashed": 0, "incomplete": 0,
        "run_missing": 0,
    }
    for attempt in attempts:
        status = attempt.get("status")
        if status in counts:
            counts[status] += 1
    return {"total": len(attempts), **counts, "status": "ok"}
