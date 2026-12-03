"""BB02: budget accounting — logical calls, API requests, CLI invocations, turns, tokens.

Metrics are accounted separately (spec line 20); authority is reservation +
settlement in this ledger, never telemetry. Hard caps stop NEW entries; a
continuation past the cap requires a new authorization record (no auto-resend of
unknown requests). CLI-internal turns cannot be hard-controlled and are recorded
as observed facts, not promises.
"""
from __future__ import annotations

import time

METRICS = ("logical_stage_calls", "api_requests", "cli_invocations", "turns", "tokens")


class BudgetError(RuntimeError):
    pass


class BudgetLedger:
    def __init__(
        self,
        *,
        planned_logical_calls: int = 11,
        hard_cap: int = 12,
        wall_clock_seconds: int = 1800,
        concurrency: int = 4,
    ):
        if hard_cap < planned_logical_calls:
            raise BudgetError("hard cap must be >= planned logical calls")
        self.planned_logical_calls = planned_logical_calls
        self.hard_cap = hard_cap
        self.wall_clock_seconds = wall_clock_seconds
        self.concurrency = concurrency
        self.metrics = {metric: 0 for metric in METRICS}
        # Per-metric caps: only CALL-LIKE metrics are capped (logical stage
        # calls by the hard cap; api requests / CLI invocations observed).
        # tokens and turns are observed facts, NOT promises — they are
        # tracked without a cap (spec line 20: never auto-controlled).
        self.metric_caps = {
            "logical_stage_calls": hard_cap,
            "api_requests": hard_cap,
            "cli_invocations": hard_cap,
            "turns": None,
            "tokens": None,
        }
        self._reached: set[str] = set()
        self._continuations: list[dict] = []
        self._started_at = time.monotonic()

    def record(self, **amounts: int) -> None:
        for metric, amount in amounts.items():
            if metric not in self.metrics:
                raise BudgetError(f"unknown metric: {metric}")
            if amount < 0:
                raise BudgetError(f"negative amount for {metric}")
            cap = self.metric_caps[metric]
            if cap is not None and self.metrics[metric] + amount > cap:
                self._reached.add(metric)
                raise BudgetError(f"{metric} would exceed the cap {cap}")
            self.metrics[metric] += amount
        if self.metrics["logical_stage_calls"] >= self.planned_logical_calls:
            self._reached.add("logical_stage_calls")

    def budget_reached(self, metric: str) -> bool:
        # Only logical stage calls are planned-budgeted; other metrics are
        # capped observations, not planned budgets.
        if metric == "logical_stage_calls":
            return metric in self._reached or self.metrics[metric] >= self.planned_logical_calls
        cap = self.metric_caps.get(metric)
        return cap is not None and metric in self._reached

    def wall_reached(self) -> bool:
        """Wall-clock budget (spec line 20): elapsed seconds vs the plan."""
        return time.monotonic() - self._started_at >= self.wall_clock_seconds

    def resend_allowed(self, *, reason: str) -> bool:
        """Unknown requests are never auto-resent; a continuation needs an
        explicit authorization record (spec line 20)."""
        if reason == "unknown_request":
            return False
        if self.budget_reached("logical_stage_calls"):
            self._continuations.append({"reason": reason, "authorized": False})
            return False
        return True

    def authorize_continuation(self, *, authorization_ref: str, cap_delta: int = 0) -> None:
        """A new authorization record may raise a cap; it never silently continues."""
        if not authorization_ref:
            raise BudgetError("continuation requires an authorization record")
        if cap_delta > 0:
            self.hard_cap += cap_delta
            for key, cap in self.metric_caps.items():
                if cap is not None:
                    self.metric_caps[key] = cap + cap_delta
            self._reached.discard("logical_stage_calls")
        self._continuations.append({"reason": "continuation", "authorized": True, "ref": authorization_ref})


def budget_reached(ledger: BudgetLedger, metric: str) -> bool:
    return ledger.budget_reached(metric)
