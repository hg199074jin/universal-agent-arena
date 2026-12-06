"""C02: strategy budgets — composed on top of BudgetLedger (single authority).

The strategy budget delegates to review/budget.py BudgetLedger so there is
one reservation/settlement authority per run (no double-counting with
deep.py's ledger). token/turn caps are OBSERVED facts (they bound
subsequent stages, never claim mid-CLI hard control); unknown cost with a
strict max_budget_usd is refused, never coerced to 0 (C-T05/C-T07).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..review.budget import BudgetLedger, BudgetError


class StrategyBudgetError(RuntimeError):
    pass


def strategy_ledger(
    strategy: str,
    config: Any,
    *,
    planned_logical_calls: int | None = None,
    hard_cap: int | None = None,
    api_request_cap: int | None = None,
    wall_clock_seconds: int = 1800,
    concurrency: int = 4,
    ledger_path: Path | str | None = None,
    run_stream: Path | str | None = None,
    plan_metadata: dict | None = None,
) -> BudgetLedger:
    """One ledger per run/strategy slice; deep orchestrators must be handed
    THIS ledger (not a fresh one) to keep a single settlement authority. R09:
    production passes ledger_path so the shared file ledger is the same book
    the deep chain charges (never bypassed).

    RC01/02: production also passes ``run_stream``; the event stream's frozen
    budget plan is then the authority and the file is only a derived cache.
    """
    caps = (getattr(config, "strategy_budget", {}) or {}).get(strategy) or {}
    planned = planned_logical_calls if planned_logical_calls is not None else int(caps.get("logical_calls", 8))
    cap = hard_cap if hard_cap is not None else int(caps.get("hard_cap", planned + 1))
    if cap < planned:
        raise StrategyBudgetError("hard cap must be >= planned logical calls")
    if api_request_cap is None:
        # RC13: each logical judge call may add up to max_tool_rounds HTTP
        # continuations, and every continuation reserves api_requests. The
        # ceiling is derived from the frozen config, not observed usage.
        review_cfg = getattr(config, "review", None)
        tool_rounds = 8
        if isinstance(review_cfg, dict):
            value = review_cfg.get("max_tool_rounds", 8)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                tool_rounds = value
        api_request_cap = cap * (1 + tool_rounds)
    return BudgetLedger(
        planned_logical_calls=planned,
        hard_cap=cap,
        api_request_cap=api_request_cap,
        wall_clock_seconds=int(caps.get("duration_seconds", wall_clock_seconds)),
        concurrency=int(caps.get("concurrency", concurrency)),
        ledger_path=ledger_path,
        run_stream=run_stream,
        plan_metadata=plan_metadata,
    )


def check_strategy_budget(ledger: BudgetLedger, *, max_budget_usd: float | None, known_cost_usd: float | None) -> None:
    """Fail-closed money gate: strict caps refuse unknown costs (C-T07)."""
    if max_budget_usd is None:
        return
    if known_cost_usd is None:
        raise StrategyBudgetError(
            "strict max_budget_usd configured but cost is unknown — refusing rather than assuming 0"
        )
    if known_cost_usd > max_budget_usd:
        raise StrategyBudgetError(f"cost {known_cost_usd} exceeds max_budget_usd {max_budget_usd}")
    if ledger.budget_reached("logical_stage_calls"):
        raise StrategyBudgetError(
            f"strategy budget reached ({ledger.metrics['logical_stage_calls']}/{ledger.hard_cap}) — "
            "continuation requires a new authorization record"
        )
