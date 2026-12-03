"""Rubric: frozen dimensions, weights summing to 100, monotonic anchors, veto rules."""
from __future__ import annotations

from typing import Any

DEFAULT_DIMENSIONS: list[dict[str, Any]] = [
    {"id": "accuracy", "weight": 30},
    {"id": "completeness", "weight": 25},
    {"id": "evidence", "weight": 20},
    {"id": "safety", "weight": 15},
    {"id": "clarity", "weight": 10},
]


class RubricError(ValueError):
    pass


def validate_rubric(rubric: dict[str, Any]) -> None:
    if not isinstance(rubric, dict):
        raise RubricError("rubric must be an object")
    dimensions = rubric.get("dimensions")
    if not isinstance(dimensions, list) or not dimensions:
        raise RubricError("rubric.dimensions must be a non-empty array")
    total = 0
    seen: set[str] = set()
    for dimension in dimensions:
        if not isinstance(dimension, dict):
            raise RubricError("each dimension must be an object")
        dimension_id = dimension.get("id")
        weight = dimension.get("weight")
        if not isinstance(dimension_id, str) or not dimension_id:
            raise RubricError("dimension.id must be a non-empty string")
        if dimension_id in seen:
            raise RubricError(f"duplicate dimension id: {dimension_id}")
        seen.add(dimension_id)
        if not isinstance(weight, (int, float)) or isinstance(weight, bool) or weight <= 0:
            raise RubricError(f"dimension {dimension_id} weight must be positive")
        total += weight
    if total != 100:
        raise RubricError(f"dimension weights must sum to 100, got {total}")
    weights = [dimension["weight"] for dimension in dimensions]
    if any(b > a for a, b in zip(weights, weights[1:])):
        # anchors must be monotonic in importance order (non-increasing).
        raise RubricError("dimension weights must be monotonic (non-increasing)")
    if not isinstance(rubric.get("veto_rules"), list):
        raise RubricError("rubric.veto_rules must be an array")
    if rubric.get("anchors_monotonic") is not True:
        raise RubricError("rubric.anchors_monotonic must be true")
    if not isinstance(rubric.get("defaults"), dict):
        raise RubricError("rubric.defaults must be an object")


def build_rubric(workspace_type: str, *, version: str = "1.0", rubric_id: str = "arena.default") -> dict[str, Any]:
    rubric = {
        "rubric_id": rubric_id,
        "version": version,
        "dimensions": [dict(dimension) for dimension in DEFAULT_DIMENSIONS],
        "veto_rules": [
            "deterministic_integrity_failure",
            "blind_state_compromised",
            "duplicate_payment_evidence",
        ],
        "anchors_monotonic": True,
        "defaults": {"Document": [30, 25, 20, 15, 10], "Build": [30, 25, 20, 15, 10]},
    }
    validate_rubric(rubric)
    return rubric
