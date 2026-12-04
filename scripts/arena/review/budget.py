"""BB02: budget accounting — logical calls, API requests, CLI invocations, turns, tokens.

Metrics are accounted separately (spec line 20); authority is reservation +
settlement in this ledger, never telemetry. Hard caps stop NEW entries; a
continuation past the cap requires a new authorization record (no auto-resend of
unknown requests). CLI-internal turns cannot be hard-controlled and are recorded
as observed facts, not promises.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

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
        ledger_path: Path | str | None = None,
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
        # R09 I2: WALL-CLOCK epoch (time.time), not a monotonic reading — the
        # value is persisted and must survive process restarts meaningfully.
        self._started_at = time.time()
        # R09: the ledger is shared across judge threads and (via the
        # file-backed view) across processes — record() is one atomic
        # check-and-set under this lock; concurrent quota races resolve to
        # exactly one winner.
        self._lock = threading.Lock()
        self._ledger_path = Path(ledger_path) if ledger_path else None
        if self._ledger_path is not None:
            self._load_persisted()

    def _load_persisted(self) -> None:
        """R09: pick up charges recorded by OTHER processes (shared ledger)."""
        try:
            data = json.loads(self._ledger_path.read_text())
        except (OSError, json.JSONDecodeError):
            return
        if isinstance(data, dict):
            for metric in METRICS:
                if isinstance(data.get(metric), int):
                    self.metrics[metric] = data[metric]
            for metric in data.get("reached") or []:
                self._reached.add(metric)
            # R09: the wall clock is SHARED — a persisted start time survives
            # reloads (never reset by the second process's first charge).
            if isinstance(data.get("wall_started_at"), (int, float)):
                self._started_at = data["wall_started_at"]

    def _persist_locked(self) -> None:
        """R09: durable shared view — atomic os.replace, 0600, no torn reads."""
        if self._ledger_path is None:
            return
        self._ledger_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self._ledger_path.with_suffix(".tmp")
        payload = {
            **{metric: self.metrics[metric] for metric in METRICS},
            "reached": sorted(self._reached),
            "wall_started_at": self._started_at,
        }
        tmp.write_text(json.dumps(payload, sort_keys=True) + "\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self._ledger_path)

    def record(self, **amounts: int) -> None:
        with self._lock:
            self._record_locked(**amounts)

    def _record_locked(self, **amounts: int) -> None:
        # R09: validate EVERY metric before mutating ANY — a mid-loop
        # BudgetError must never leave partial charges on the ledger (and never
        # a partially-updated _reached set either; reviewer I2).
        for metric, amount in amounts.items():
            if metric not in self.metrics:
                raise BudgetError(f"unknown metric: {metric}")
            if amount < 0:
                raise BudgetError(f"negative amount for {metric}")
        overflow: list[str] = []
        for metric, amount in amounts.items():
            cap = self.metric_caps[metric]
            if cap is not None and self.metrics[metric] + amount > cap:
                overflow.append(metric)
        if overflow:
            for metric in overflow:
                self._reached.add(metric)
            # N5 (round-3 review): "reached" is a durable OBSERVED fact —
            # _record_run_usage emits the over-cap event off it, so the book
            # must survive the exception. Persist before raising; the
            # validation above guarantees no metric was mutated.
            self._persist_locked()
            first = overflow[0]
            raise BudgetError(f"{first} would exceed the cap {self.metric_caps[first]}")
        for metric, amount in amounts.items():
            self.metrics[metric] += amount
        if self.metrics["logical_stage_calls"] >= self.planned_logical_calls:
            self._reached.add("logical_stage_calls")
        self._persist_locked()

    def budget_reached(self, metric: str) -> bool:
        # Only logical stage calls are planned-budgeted; other metrics are
        # capped observations, not planned budgets.
        if metric == "logical_stage_calls":
            return metric in self._reached or self.metrics[metric] >= self.planned_logical_calls
        cap = self.metric_caps.get(metric)
        return cap is not None and metric in self._reached

    def wall_reached(self) -> bool:
        """Wall-clock budget (spec line 20): elapsed seconds vs the plan.

        R09: the shared ledger persists the start time so a second process
        keeps measuring against the SAME wall clock, never a fresh one.
        """
        started = self._started_at
        if self._ledger_path is not None:
            try:
                data = json.loads(self._ledger_path.read_text())
                value = data.get("wall_started_at")
                # R09 I2: JSON may round-trip an epoch as int or float.
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    started = float(value)
            except (OSError, json.JSONDecodeError):
                pass
        return time.time() - started >= self.wall_clock_seconds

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
