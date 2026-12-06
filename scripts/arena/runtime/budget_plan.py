"""RC01/RC02: frozen budget plan and event-sourced budget projection.

The run's authoritative event stream owns the budget: one BUDGET_PLAN_FROZEN
event fixes caps/deadline/roles, every reservation is an EXTERNAL_INTENT, every
internal logical charge is a BUDGET_CHARGED event, and ``budget-ledger.json`` is
only a derived cache of this projection. A missing or corrupt cache is rebuilt
from the stream (never treated as zero); a legacy run that already spent budget
without a frozen plan refuses further external calls.

All functions in this module are pure unless they receive an already-locked
``LockedStream`` from ``runtime.events``.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

METRICS = (
    "logical_stage_calls",
    "api_requests",
    "tool_rounds",
    "cli_invocations",
    "turns",
    "tokens",
)

PLAN_KIND = "BUDGET_PLAN_FROZEN"
CHARGE_KIND = "BUDGET_CHARGED"
RELEASE_KIND = "BUDGET_RELEASED"
MARK_KIND = "BUDGET_MARKED_REACHED"
USAGE_KINDS = frozenset({"EXTERNAL_INTENT", CHARGE_KIND, RELEASE_KIND})


class BudgetPlanError(RuntimeError):
    pass


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def compute_plan_hash(plan: dict) -> str:
    body = {key: value for key, value in plan.items() if key != "plan_hash"}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def _validated_metric_map(values: Any, *, label: str) -> dict[str, int]:
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise BudgetPlanError(f"{label} must be an object")
    result: dict[str, int] = {}
    for metric, amount in values.items():
        if metric not in METRICS:
            raise BudgetPlanError(f"{label} has unknown metric {metric!r}")
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise BudgetPlanError(f"{label}.{metric} must be a non-negative integer")
        result[metric] = amount
    return result


def find_plan(records: list[Any]) -> dict | None:
    """Return the single validated frozen plan, or None."""
    plan = None
    for record in records:
        event = record.event
        if event.get("kind") != PLAN_KIND:
            continue
        payload = event.get("payload")
        if not isinstance(payload, dict):
            raise BudgetPlanError("frozen budget plan payload is not an object")
        stored = payload.get("plan_hash")
        computed = compute_plan_hash(payload)
        if not isinstance(stored, str) or stored != computed:
            raise BudgetPlanError("frozen budget plan hash mismatch (plan tampered)")
        if plan is not None and plan.get("plan_hash") != stored:
            raise BudgetPlanError("run has two conflicting frozen budget plans")
        plan = payload
    return plan


def project_usage(records: list[Any], opening: dict | None = None) -> tuple[dict[str, int], set[str]]:
    """Derive usage from the event stream (the single authority).

    EXTERNAL_INTENT reservations, BUDGET_CHARGED amounts and BUDGET_RELEASED
    refunds are added; a release that would go negative fails closed.
    """
    usage = {metric: 0 for metric in METRICS}
    reached: set[str] = set()
    if opening:
        for metric, amount in _validated_metric_map(opening, label="opening_usage").items():
            usage[metric] = amount
    for record in records:
        event = record.event
        kind = event.get("kind")
        payload = event.get("payload") or {}
        if kind == "EXTERNAL_INTENT":
            for metric, amount in _validated_metric_map(payload.get("reserved"), label="reserved").items():
                usage[metric] += amount
        elif kind == CHARGE_KIND:
            for metric, amount in _validated_metric_map(payload.get("amounts"), label="charge").items():
                usage[metric] += amount
        elif kind == RELEASE_KIND:
            for metric, amount in _validated_metric_map(payload.get("amounts"), label="release").items():
                if usage[metric] - amount < 0:
                    raise BudgetPlanError(f"budget release would underflow {metric}")
                usage[metric] -= amount
        elif kind == MARK_KIND:
            metric = payload.get("metric")
            if metric in METRICS:
                reached.add(str(metric))
    return usage, reached


def _run_started_epoch(records: list[Any]) -> float | None:
    for record in records:
        event = record.event
        if event.get("kind") != "RUN_CREATED":
            continue
        value = event.get("occurred_at")
        if not isinstance(value, str) or not value.endswith("Z"):
            continue
        try:
            return datetime.fromisoformat(value[:-1] + "+00:00").timestamp()
        except ValueError:
            continue
    return None


def build_plan(
    *,
    ledger,
    run_id: str,
    records: list[Any],
    strategy: str | None = None,
    config_fingerprint: str | None = None,
    role_plan: dict | None = None,
) -> dict:
    now = datetime.now(timezone.utc)
    started = _run_started_epoch(records) or now.timestamp()
    raw_wall = getattr(ledger, "wall_clock_seconds", 1800)
    wall_seconds = int(raw_wall) if raw_wall is not None else 1800
    opening = {metric: int(getattr(ledger, "metrics", {}).get(metric, 0) or 0) for metric in METRICS}
    reached = sorted(getattr(ledger, "_reached", set()) or [])
    caps = {
        "logical_stage_calls": int(getattr(ledger, "hard_cap", 12)),
        "api_requests": int(
            getattr(ledger, "api_request_cap", None) or getattr(ledger, "hard_cap", 12)
        ),
        "cli_invocations": int(getattr(ledger, "hard_cap", 12)),
        "tool_rounds": None,
        "turns": None,
        "tokens": None,
    }
    plan = {
        "schema_version": 1,
        "run_id": run_id,
        "strategy": strategy,
        "planned_logical_calls": int(getattr(ledger, "planned_logical_calls", 11)),
        "hard_cap": int(getattr(ledger, "hard_cap", 12)),
        "metric_caps": caps,
        "wall_clock_seconds": wall_seconds,
        "concurrency": int(getattr(ledger, "concurrency", 4)),
        "deadline_epoch": started + wall_seconds,
        "deadline_utc": datetime.fromtimestamp(started + wall_seconds, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z"),
        "created_at_utc": now.isoformat().replace("+00:00", "Z"),
        # Explicit migration fact: counters already spent before the first
        # frozen plan was written are carried as an opening balance, never
        # guessed and never silently reset to zero.
        "opening_usage": opening,
        "opening_reached": reached,
        "config_fingerprint": config_fingerprint,
        "role_plan": role_plan or {},
    }
    plan["plan_hash"] = compute_plan_hash(plan)
    return plan


def ensure_plan_locked(
    view,
    *,
    ledger,
    run_id: str,
    strategy: str | None = None,
    config_fingerprint: str | None = None,
    role_plan: dict | None = None,
) -> dict:
    """Return the frozen plan, freezing it once on the first budget mutation.

    A run that already has usage events but no plan predates the frozen-plan
    contract; its remaining budget cannot be proven, so further external calls
    are refused instead of inventing a cap.
    """
    plan = find_plan(view.records)
    if plan is not None:
        return plan
    if any((record.event.get("kind") in USAGE_KINDS) for record in view.records):
        raise BudgetPlanError(
            "run has budget usage events but no frozen budget plan; refusing further external calls"
        )
    from .events import append_locked

    plan = build_plan(
        ledger=ledger,
        run_id=run_id,
        records=view.records,
        strategy=strategy,
        config_fingerprint=config_fingerprint,
        role_plan=role_plan,
    )
    append_locked(
        view,
        PLAN_KIND,
        plan,
        idempotency_key=f"budget-plan:{run_id}",
        visibility="private",
    )
    return plan


def check_budget(plan: dict, usage: dict[str, int], amounts: dict[str, int], *, now: float | None = None) -> None:
    """Fail closed if a new reservation would exceed the FROZEN caps/deadline."""
    if not isinstance(amounts, dict):
        raise BudgetPlanError("reservation amounts must be an object")
    caps = plan.get("metric_caps") or {}
    if not isinstance(caps, dict):
        raise BudgetPlanError("frozen plan metric_caps is not an object")
    for metric, amount in amounts.items():
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise BudgetPlanError(f"reservation {metric} must be a non-negative integer")
        if metric not in METRICS:
            raise BudgetPlanError(f"unknown budget metric {metric!r}")
        cap = caps.get(metric)
        if cap is not None:
            if isinstance(cap, bool) or not isinstance(cap, int) or cap < 0:
                raise BudgetPlanError(f"frozen cap for {metric} is invalid")
            if usage.get(metric, 0) + amount > cap:
                raise BudgetPlanError(f"{metric} would exceed the frozen cap {cap}")
    deadline = plan.get("deadline_epoch")
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
        raise BudgetPlanError("frozen plan has no valid deadline")
    current = now if now is not None else datetime.now(timezone.utc).timestamp()
    if current > float(deadline):
        raise BudgetPlanError("frozen run deadline exceeded; no new external call may start")


def remaining_seconds(plan: dict, *, now: float | None = None) -> float:
    deadline = plan.get("deadline_epoch")
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
        raise BudgetPlanError("frozen plan has no valid deadline")
    current = now if now is not None else datetime.now(timezone.utc).timestamp()
    return max(0.0, float(deadline) - current)
