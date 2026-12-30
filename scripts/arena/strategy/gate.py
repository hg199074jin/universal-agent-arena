"""C01: six-strategy gate — legal states/roles/bounds per frozen matrix.

direct: single execution + deterministic verification (no peer/panel review)
review: 1+1 with R11a/R11b (Standard panel; Deep is the four-agent chain)
race: independent multi-worker
debate: reuses Deep (run_review + run_deep_review + arbitration)
team: heterogeneous subtasks, never ranked, integration acceptance first
hybrid: same-(task_ref, baseline_group) sub-races only
Missing necessary review is REFUSED, never fabricated (C-T02).

CR-029 drift note: ``max_candidates``/``min_candidates`` are NODE bounds, and
``review``/``debate`` are the only strategies with a Deep plan (RC09) — but
``requires_deep_review`` is DEPTH-INDEPENDENT by contract (it answers "which
strategies have a Deep review chain"), so a review run at Standard depth does
not require the Deep chain. The bounds table below is the authority the unit
tests pin; do not widen it here.
"""
from __future__ import annotations

from typing import Any

STRATEGY_BOUNDS = {
    "direct": {"quick": False, "review_depth": {"Standard"}, "min_candidates": 1, "max_candidates": 1},
    "review": {"quick": False, "review_depth": {"Standard", "Deep"}, "min_candidates": 2, "max_candidates": 2},
    "race": {"quick": True, "review_depth": {"Standard"}, "min_candidates": 2, "max_candidates": 4},
    "debate": {"quick": False, "review_depth": {"Deep"}, "min_candidates": 2, "max_candidates": 4},
    "team": {"quick": False, "review_depth": {"Standard"}, "min_candidates": 1, "max_candidates": 4},
    "hybrid": {"quick": False, "review_depth": {"Standard"}, "min_candidates": 2, "max_candidates": 4},
}


class GateError(ValueError):
    pass


def gate_strategy(
    strategy: str,
    *,
    review_depth: str,
    quick: bool,
    node_count: int,
) -> None:
    """Fail-closed strategy gate (frozen compatibility matrix)."""
    spec = STRATEGY_BOUNDS.get(strategy)
    if spec is None:
        raise GateError(f"unsupported strategy: {strategy}")
    if review_depth not in spec["review_depth"]:
        raise GateError(f"{strategy} strategy does not support review_depth={review_depth}")
    if quick and not spec["quick"]:
        raise GateError(f"{strategy} strategy does not support the quick preset")
    if not (spec["min_candidates"] <= node_count <= spec["max_candidates"]):
        raise GateError(f"{strategy} expects {spec['min_candidates']}-{spec['max_candidates']} nodes, got {node_count}")


def requires_deep_review(strategy: str) -> bool:
    """Strategies whose verdict freeze requires completed Deep (R11b)."""
    return strategy in {"review", "debate"}


def requires_peer_review(strategy: str) -> bool:
    """Direct is the ONLY strategy without a peer/panel review stage."""
    return strategy != "direct"


def ranking_bound(strategy: str, candidates: list[dict[str, Any]]) -> None:
    """Hybrid ranking is confined to same-(task_ref, baseline_group)."""
    if strategy == "hybrid":
        for left in candidates:
            for right in candidates:
                if left is right:
                    continue
                if _shares_baseline(left, right):
                    continue
                raise GateError(
                    "hybrid ranking compares only same-baseline candidates "
                    "(task_ref and baseline_group must match)"
                )
    elif strategy == "team":
        if len(candidates) > 1:
            raise GateError("team never ranks heterogeneous subtasks")


def _shares_baseline(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return (
        left.get("task_ref") == right.get("task_ref")
        and (left.get("baseline_group") or left.get("node_id")) == (right.get("baseline_group") or right.get("node_id"))
    )
