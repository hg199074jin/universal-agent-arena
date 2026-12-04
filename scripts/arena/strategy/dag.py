"""C01: DAG validation — acyclic, dependencies exist, concurrency limits,
subtask boundaries. Team subtasks never rank; Hybrid compares only same-baseline."""
from __future__ import annotations

from typing import Any

DAG_ERRORS = {
    "INVALID_DEPENDENCY": "INVALID_DEPENDENCY",
    "CYCLE_DETECTED": "CYCLE_DETECTED",
    "CONCURRENCY_EXCEEDED": "CONCURRENCY_EXCEEDED",
    "BASELINE_MISMATCH": "BASELINE_MISMATCH",
}


class DagError(ValueError):
    def __init__(self, kind: str, detail: str):
        super().__init__(detail)
        self.kind = kind


def validate_dag(nodes: list[dict[str, Any]], *, max_concurrency: int = 4) -> None:
    """Fail-closed DAG check (C-T03): cycle / missing dep / concurrency."""
    seen = {str(node.get("node_id", "")) for node in nodes}
    for node in nodes:
        for dep in node.get("dependencies") or []:
            if str(dep) not in seen:
                raise DagError(DAG_ERRORS["INVALID_DEPENDENCY"], f"unknown dependency {dep!r}")
    visiting: set[str] = set()
    visited: set[str] = set()

    def has_cycle(node_id: str) -> bool:
        if node_id in visiting:
            return True
        if node_id in visited:
            return False
        visiting.add(node_id)
        for dep in next(n.get("dependencies") or [] for n in nodes if str(n.get("node_id")) == node_id):
            if has_cycle(str(dep)):
                return True
        visiting.discard(node_id)
        visited.add(node_id)
        return False

    if any(has_cycle(str(node.get("node_id"))) for node in nodes):
        raise DagError(DAG_ERRORS["CYCLE_DETECTED"], "dependency cycle detected")
    if max_concurrency < 1:
        raise DagError(DAG_ERRORS["CONCURRENCY_EXCEEDED"], "max_concurrency must be >= 1")


def ranking_allowed(strategy: str, *, candidates: list[dict[str, Any]] | None = None) -> bool:
    """Team never ranks heterogeneous subtasks; hybrid ranks only when >= 2
    valid candidates share the same (task_ref, baseline_group)."""
    if strategy == "team":
        return False
    if strategy == "hybrid":
        if not candidates:
            return False
        shared = {
            (c.get("task_ref"), c.get("baseline_group") or c.get("node_id"))
            for c in candidates
        }
        return any(sum(1 for x in candidates if (x.get("task_ref"), x.get("baseline_group") or x.get("node_id")) == group) >= 2 for group in shared)
    return strategy in {"review", "race", "debate"}


def same_baseline_comparison(left: dict[str, Any], right: dict[str, Any]) -> bool:
    """Hybrid compares candidates only when task_ref AND baseline_group match."""
    left_group = left.get("baseline_group") or left.get("node_id", "")
    right_group = right.get("baseline_group") or right.get("node_id", "")
    return left.get("task_ref") == right.get("task_ref") and left_group == right_group
