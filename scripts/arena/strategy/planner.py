"""C01: deterministic execution-plan generation.

Same content inputs -> same plan_hash/policy_hash (C-T01). The plan is built
from task CONTENT (sha256 of task_text, never a path), input CONTENT hashes,
and policy fields only — never create_key/session/run ids/absolute paths.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

STRATEGIES = ("direct", "review", "race", "debate", "team", "hybrid")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class PlanError(ValueError):
    pass


def build_execution_plan(
    *,
    task_text: str,
    input_hash: str,
    workspace_type: str,
    race_type: str | None,
    review_depth: str,
    strategy: str,
    permissions: dict[str, Any],
    limits: dict[str, Any],
    risk: str | None,
    pack_ref: str | None = None,
    pack_hash: str | None = None,
    nodes: list[dict[str, Any]] | None = None,
    selection_reason: str | None = None,
    strategy_budget: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One canonical plan; canonical fields are hashed, ephemeral ones never."""
    if strategy not in STRATEGIES:
        raise PlanError(f"unsupported strategy: {strategy}")
    if strategy == "direct" and review_depth != "Standard":
        raise PlanError("direct strategy supports review_depth=Standard only")
    if strategy == "race" and review_depth != "Standard":
        raise PlanError("race strategy supports review_depth=Standard only")
    if strategy == "debate" and review_depth != "Deep":
        raise PlanError("debate strategy reuses Deep and requires review_depth=Deep")
    if review_depth == "Deep" and strategy not in {"review", "debate"}:
        raise PlanError(
            f"{strategy} + Deep has no executable review plan; use Standard or "
            "strategy=review/debate"
        )
    if not nodes:
        nodes = [{"node_id": "n1", "role": "worker", "task_ref": "default", "dependencies": []}]
    validation_error = _validate_nodes(nodes)
    if validation_error:
        raise PlanError(validation_error)
    task_hash = _sha256(task_text)
    if selection_reason is None:
        selection_reason = f"strategy={strategy}; review_depth={review_depth}"
    # RC09: ONE canonical role plan per strategy/depth (the four fixed duties,
    # their dependencies, required flags and reserved logical/API/CLI/tool/time).
    # It is a pure function of two fields ALREADY in the canonical hash, so
    # storing it does not change existing plan hashes; consumers recompute and
    # compare ``role_plan_hash`` so a rewritten role list is refused.
    from ..review.panel import deep_role_plan, standard_role_plan

    role_plan = deep_role_plan(strategy) if review_depth == "Deep" else standard_role_plan(strategy)
    role_plan_hash = _sha256(_canonical(role_plan))
    execution_part = [
        1,
        task_hash,
        input_hash,
        workspace_type,
        race_type,
        review_depth,
        strategy,
        nodes,
        risk,
        permissions,
        limits,
        selection_reason,
        pack_ref,
    ]
    policy_part = [
        workspace_type,
        race_type,
        review_depth,
        strategy,
        permissions,
        limits,
        risk,
        strategy_budget,
        pack_ref,
    ]
    if pack_ref:
        # Only a selected pack contributes its frozen hash. Plans with no pack
        # keep their pre-V8 canonical hash, so existing frozen plans still
        # match; a pack plan changes because it now cites the exact content.
        execution_part.append(pack_hash)
        policy_part.append(pack_hash)
    policy_hash = _sha256(_canonical(policy_part))
    plan_hash = _sha256(_canonical(execution_part + [policy_hash]))
    return {
        "version": 1,
        "task_hash": task_hash,
        "input_hash": input_hash,
        "workspace_type": workspace_type,
        "race_type": race_type,
        "review_depth": review_depth,
        "strategy": strategy,
        "nodes": nodes,
        "role_plan": role_plan,
        "role_plan_hash": role_plan_hash,
        "execution_plan": {"plan_hash": plan_hash, "policy_hash": policy_hash,
                           "pack_ref": pack_ref, "pack_hash": pack_hash,
                           "role_plan_hash": role_plan_hash},
        "risk": risk,
        "permissions": permissions,
        "limits": limits,
        "selection_reason": selection_reason,
        "policy_hash": policy_hash,
        "plan_hash": plan_hash,
        "pack_ref": pack_ref,
        "pack_hash": pack_hash,
    }


def _validate_nodes(nodes: list[dict[str, Any]]) -> str | None:
    seen = {str(node.get("node_id", "")) for node in nodes}
    if not seen:
        return "nodes must carry at least one node_id"
    if len(seen) != len(nodes):
        return "node_id values must be unique"
    for node in nodes:
        for dep in node.get("dependencies") or []:
            if str(dep) not in seen:
                return f"unknown dependency {dep!r} on node {node.get('node_id')!r}"
    if _has_cycle(nodes):
        return "dependency cycle detected"
    return None


def _has_cycle(nodes: list[dict[str, Any]]) -> bool:
    adjacency = {str(node.get("node_id", "")): [str(d) for d in (node.get("dependencies") or [])] for node in nodes}
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node_id: str) -> bool:
        if node_id in visiting:
            return True
        if node_id in visited:
            return False
        visiting.add(node_id)
        for dep in adjacency.get(node_id, []):
            if visit(dep):
                return True
        visiting.discard(node_id)
        visited.add(node_id)
        return False

    return any(visit(node_id) for node_id in adjacency)


def plan_seed(*, strategy: str, workspace_type: str, review_depth: str, race_type: str | None) -> str:
    """Rule-based strategy recommendation (plan line 18: user override wins)."""
    if strategy:
        return strategy
    if workspace_type == "Build" and race_type == "Track":
        return "team"
    if review_depth == "Deep":
        return "debate"
    return "race"
