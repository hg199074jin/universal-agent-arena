"""BB02: budget accounting — logical calls, API requests, CLI invocations, turns, tokens.

Metrics are accounted separately (spec line 20); authority is reservation +
settlement in this ledger, never telemetry. Hard caps stop NEW entries; a
continuation past the cap requires a new authorization record (no auto-resend of
unknown requests). CLI-internal turns cannot be hard-controlled and are recorded
as observed facts, not promises.
"""
from __future__ import annotations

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
        self._reached: set[str] = set()
        self._continuations: list[dict] = []

    def record(self, **amounts: int) -> None:
        for metric, amount in amounts.items():
            if metric not in self.metrics:
                raise BudgetError(f"unknown metric: {metric}")
            if amount < 0:
                raise BudgetError(f"negative amount for {metric}")
            if metric == "logical_stage_calls" and (
                self.metrics[metric] + amount > self.hard_cap
            ):
                self._reached.add(metric)
                raise BudgetError(
                    f"logical_stage_calls would exceed the hard cap {self.hard_cap}"
                )
            self.metrics[metric] += amount
        if any(self.metrics[m] >= self.planned_logical_calls for m in ("logical_stage_calls",)):
            self._reached.add("logical_stage_calls")

    def budget_reached(self, metric: str) -> bool:
        return metric in self._reached or (
            metric in self.metrics and self.metrics[metric] >= self.planned_logical_calls
        )

    def resend_allowed(self, *, reason: str) -> bool:
        """Unknown requests are never auto-resent; a continuation needs an
        explicit authorization record (spec line 20)."""
        if reason == "unknown_request":
            return False
        if self.budget_reached("logical_stage_calls"):
            self._continuations.append({"reason": reason, "authorized": False})
            return False
        return True

    def authorize_continuation(self, *, authorization_ref: str) -> None:
        if not authorization_ref:
            raise BudgetError("continuation requires an authorization record")
        self._continuations.append({"reason": "continuation", "authorized": True, "ref": authorization_ref})


def budget_reached(ledger: BudgetLedger, metric: str) -> bool:
    return ledger.budget_reached(metric)
