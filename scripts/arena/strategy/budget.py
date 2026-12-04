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
    wall_clock_seconds: int = 1800,
    concurrency: int = 4,
    ledger_path: Path | str | None = None,
) -> BudgetLedger:
    """One ledger per run/strategy slice; deep orchestrators must be handed
    THIS ledger (not a fresh one) to keep a single settlement authority. R09:
    production passes ledger_path so the shared file ledger is the same book
    the deep chain charges (never bypassed)."""
    caps = (getattr(config, "strategy_budget", {}) or {}).get(strategy) or {}
    planned = planned_logical_calls if planned_logical_calls is not None else int(caps.get("logical_calls", 8))
    cap = hard_cap if hard_cap is not None else int(caps.get("hard_cap", planned + 1))
    if cap < planned:
        raise StrategyBudgetError("hard cap must be >= planned logical calls")
    return BudgetLedger(
        planned_logical_calls=planned,
        hard_cap=cap,
        wall_clock_seconds=int(caps.get("duration_seconds", wall_clock_seconds)),
        concurrency=int(caps.get("concurrency", concurrency)),
        ledger_path=ledger_path,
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
