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
import uuid
from pathlib import Path

from ..runtime.budget_plan import (
    CHARGE_KIND,
    MARK_KIND,
    METRICS,
    RELEASE_KIND,
    BudgetPlanError,
    check_budget,
    ensure_plan_locked,
    find_plan,
    project_usage,
    remaining_seconds,
)


class BudgetError(RuntimeError):
    pass


class BudgetLedger:
    def __init__(
        self,
        *,
        planned_logical_calls: int = 11,
        hard_cap: int = 12,
        api_request_cap: int | None = None,
        wall_clock_seconds: int = 1800,
        concurrency: int = 4,
        ledger_path: Path | str | None = None,
        run_stream: Path | str | None = None,
        plan_metadata: dict | None = None,
    ):
        if hard_cap < planned_logical_calls:
            raise BudgetError("hard cap must be >= planned logical calls")
        if api_request_cap is None:
            api_request_cap = hard_cap
        if (
            not isinstance(api_request_cap, int)
            or isinstance(api_request_cap, bool)
            or api_request_cap < hard_cap
        ):
            raise BudgetError("api request cap must be an integer >= hard cap")
        self.planned_logical_calls = planned_logical_calls
        self.hard_cap = hard_cap
        self.api_request_cap = api_request_cap
        self.wall_clock_seconds = wall_clock_seconds
        self.concurrency = concurrency
        self.metrics = {metric: 0 for metric in METRICS}
        # Per-metric caps: only CALL-LIKE metrics are capped (logical stage
        # calls by the hard cap; api requests / CLI invocations observed).
        # tokens and turns are observed facts, NOT promises — they are
        # tracked without a cap (spec line 20: never auto-controlled).
        self.metric_caps = {
            "logical_stage_calls": hard_cap,
            # RC13: every HTTP request reserves api_requests, including each
            # tool continuation (10 §2). A real judge role may therefore add
            # up to review.max_tool_rounds requests on top of its logical
            # call; a cap equal to hard_cap would block every tool-using role
            # after one round. Callers that do not run tools keep hard_cap.
            "api_requests": api_request_cap,
            "tool_rounds": None,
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
        self._corrupt_reason: str | None = None
        self._ledger_path = Path(ledger_path) if ledger_path else None
        # RC01/02: when bound to a run event stream the stream is the ONE
        # authority; ledger_path is only a derived cache of its projection.
        self._run_stream = Path(run_stream) if run_stream else None
        self._plan_metadata = dict(plan_metadata or {})
        if self._ledger_path is not None:
            self._load_persisted()
        if self._run_stream is not None:
            self._load_frozen_plan()

    def _load_frozen_plan(self) -> None:
        """Adopt a frozen plan's caps and event projection, if one exists.

        A missing plan is not an error here (the first mutation freezes it);
        an unreadable/tampered stream fails closed on that mutation.
        """
        try:
            from ..runtime.events import replay

            records = replay(self._run_stream)
            plan = find_plan(records)
            if plan is None:
                return
            self._apply_plan(plan)
            usage, reached = project_usage(records, plan.get("opening_usage"))
            self.metrics = {metric: int(usage.get(metric, 0)) for metric in METRICS}
            self._reached = set(plan.get("opening_reached") or []) | reached
        except Exception:
            # Never adopt a half-valid plan; the mutation path will either
            # rebuild from the stream under lock or fail closed there.
            self._corrupt_reason = "budget stream unreadable at construction"

    def _apply_plan(self, plan: dict) -> None:
        """Make construction-time caps agree with the frozen plan (no expansion)."""
        try:
            planned = int(plan["planned_logical_calls"])
            hard = int(plan["hard_cap"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BudgetPlanError("frozen plan is missing planned/hard caps") from exc
        if hard < planned or planned < 0:
            raise BudgetPlanError("frozen plan caps are inconsistent")
        self.planned_logical_calls = planned
        self.hard_cap = hard
        self.wall_clock_seconds = int(plan.get("wall_clock_seconds", self.wall_clock_seconds))
        self.concurrency = int(plan.get("concurrency", self.concurrency))
        caps = plan.get("metric_caps")
        if isinstance(caps, dict):
            self.metric_caps = {
                metric: (int(caps[metric]) if isinstance(caps.get(metric), int)
                         and not isinstance(caps.get(metric), bool) else None)
                for metric in METRICS
            }
            api_cap = caps.get("api_requests")
            if isinstance(api_cap, int) and not isinstance(api_cap, bool) and api_cap >= hard:
                self.api_request_cap = api_cap

    def adopt_plan(self, plan: dict) -> None:
        """Adopt frozen caps from the authoritative stream (thread-safe)."""
        with self._lock:
            self._apply_plan(plan)

    def _load_persisted(self) -> None:
        """Construction-time read: tolerate an unusable file.

        The strict check happens inside record() (inside the OS lock). A
        constructor failing would prevent callers from ever reaching the
        fail-closed path they can catch as BudgetError.
        """
        try:
            self._reload_locked()
        except BudgetError:
            self._corrupt_reason = "ledger unreadable at construction"

    def _reload_locked(self) -> None:
        """Re-read the authoritative file. Called INSIDE the OS lock only.

        F-R05a: a ledger constructed in one process must never act on its
        construction-time snapshot — every reserve/settle re-reads the
        authoritative state inside the companion OS lock so two processes
        cannot both win the last unit.
        """
        if self._ledger_path is None:
            return
        try:
            data = json.loads(self._ledger_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            # Corrupt/non-object ledger is NEVER silently treated as zero
            # balance: reset to the persisted facts we can trust and keep going
            # only with an explicit, observable marker.
            raise BudgetError(
                f"budget ledger is not a JSON object: {self._ledger_path}"
            )
        for metric in METRICS:
            value = data.get(metric)
            if isinstance(value, bool):
                raise BudgetError(f"budget ledger {metric} must be an integer, not bool")
            if isinstance(value, int):
                self.metrics[metric] = value
            elif value is not None:
                raise BudgetError(f"budget ledger {metric} has invalid type {type(value).__name__}")
        self._reached = {
            metric for metric in (data.get("reached") or []) if isinstance(metric, str)
        }
        started = data.get("wall_started_at")
        if isinstance(started, bool):
            raise BudgetError("budget ledger wall_started_at must be numeric, not bool")
        if isinstance(started, (int, float)):
            self._started_at = float(started)

    def _persist_locked(self) -> None:
        """R09/F-R05a: durable shared view — unique tmp, fsync, atomic replace.

        The tmp name carries pid+uuid so two processes can never rename each
        other's in-flight temp file (the pre-fix crash in the RED probe).
        """
        if self._ledger_path is None:
            return
        self._ledger_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self._ledger_path.with_name(
            f".{self._ledger_path.name}.{os.getpid()}.{uuid.uuid4().hex[:12]}.tmp"
        )
        payload = {
            **{metric: self.metrics[metric] for metric in METRICS},
            "reached": sorted(self._reached),
            "wall_started_at": self._started_at,
        }
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        try:
            os.replace(tmp, self._ledger_path)
        except BaseException:
            # Never leave a stray temp file behind on failure.
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        try:
            dir_fd = os.open(self._ledger_path.parent, os.O_RDONLY)
        except OSError:
            return
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            os.close(dir_fd)

    def record(self, **amounts: int) -> None:
        """Reserve `amounts` atomically — cross-process safe (F-R05a).

        The critical section is held under BOTH the in-process thread lock and
        the companion OS file lock, and it RE-READS the authoritative file
        before deciding. Two independent processes racing for the last unit
        therefore resolve to exactly one winner; the loser gets BudgetError,
        never an unhandled rename error.

        RC01/02: when a run stream is bound, the decision is made from the
        stream projection under the stream's own lock, the charge is appended
        as BUDGET_CHARGED, and only then is the derived cache refreshed.
        """
        with self._lock:
            if self._run_stream is not None:
                self._record_stream_locked(amounts)
                return
            if self._ledger_path is None:
                self._record_locked(**amounts)
                return
            from ..runtime.locks import StreamWriteLock

            # The companion lock guards a SIBLING file, never the replaced data
            # file (locking a file we rename would be meaningless).
            with StreamWriteLock(self._ledger_path):
                # Strictly re-read the authoritative file INSIDE the OS lock.
                self._reload_locked()
                self._record_locked(**amounts)

    def _record_stream_locked(self, amounts: dict[str, int]) -> None:
        """Event-stream charge: check the frozen plan and append one fact."""
        from ..runtime.events import append_locked, read_recover_locked
        from ..runtime.locks import StreamWriteLock

        with StreamWriteLock(self._run_stream):
            view = read_recover_locked(
                self._run_stream,
                run_id=str(self._plan_metadata.get("run_id") or "") or None,
            )
            plan = ensure_plan_locked(
                view,
                ledger=self,
                run_id=str(self._plan_metadata.get("run_id") or view.stream_id),
                strategy=self._plan_metadata.get("strategy"),
                config_fingerprint=self._plan_metadata.get("config_fingerprint"),
                role_plan=self._plan_metadata.get("role_plan"),
            )
            self._apply_plan(plan)
            usage, reached = project_usage(view.records, plan.get("opening_usage"))
            check_budget(plan, usage, amounts)
            append_locked(
                view,
                CHARGE_KIND,
                {"amounts": dict(amounts), "reason": self._plan_metadata.get("charge_reason")},
                idempotency_key=f"budget-charge:{plan.get('run_id')}:{uuid.uuid4().hex}",
                visibility="private",
            )
            usage, reached = project_usage(view.records, plan.get("opening_usage"))
            self._sync_from_usage(plan, usage, reached)

    def _sync_from_usage(self, plan: dict, usage: dict[str, int], reached: set[str]) -> None:
        """Refresh the DERIVED cache from an event projection.

        The caller holds the stream lock (when there is one) and this object's
        thread lock; only the ledger cache lock is taken here, preserving the
        stream -> ledger lock order used by the legacy path.
        """
        reached = set(plan.get("opening_reached") or []) | set(reached)
        if usage.get("logical_stage_calls", 0) >= self.planned_logical_calls:
            reached.add("logical_stage_calls")
        if self._ledger_path is None:
            self.metrics = {metric: int(usage.get(metric, 0)) for metric in METRICS}
            self._reached = reached
            return
        from ..runtime.locks import StreamWriteLock

        with StreamWriteLock(self._ledger_path):
            # Do NOT reload the cache: the event projection just computed from
            # the authoritative stream wins over any stale/corrupt JSON.
            self.metrics = {metric: int(usage.get(metric, 0)) for metric in METRICS}
            self._reached = reached
            self._persist_locked()

    def apply_event_projection(self, usage: dict[str, int], reached: set[str] | None = None) -> None:
        """Public cache sync for a reservation already committed to the stream."""
        plan = None
        try:
            from ..runtime.events import replay

            if self._run_stream is not None:
                plan = find_plan(replay(self._run_stream))
        except Exception:
            plan = None
        with self._lock:
            self._sync_from_usage(plan or {}, usage, set(reached or ()))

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

    def release(self, **amounts: int) -> None:
        """Undo a reservation that is PROVABLY unused (10 §2).

        Only legal when the caller can show the external request was never sent
        — e.g. the durable intent itself failed to append. A call with an
        unknown outcome must keep its reservation, so this is deliberately not
        a general "refund" API.
        """
        with self._lock:
            if self._run_stream is not None:
                self._release_stream_locked(amounts)
                return
            if self._ledger_path is not None:
                from ..runtime.locks import StreamWriteLock

                with StreamWriteLock(self._ledger_path):
                    self._reload_locked()
                    for metric, amount in amounts.items():
                        if metric not in self.metrics:
                            raise BudgetError(f"unknown metric: {metric}")
                        if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
                            raise BudgetError(f"invalid release amount for {metric}")
                        if amount > self.metrics[metric]:
                            raise BudgetError(
                                f"cannot release {amount} of {metric}: only "
                                f"{self.metrics[metric]} reserved"
                            )
                    for metric, amount in amounts.items():
                        self.metrics[metric] -= amount
                    # A released reservation no longer justifies a "reached" flag.
                    for metric, amount in amounts.items():
                        cap = self.metric_caps.get(metric)
                        if cap is not None and self.metrics[metric] < cap:
                            self._reached.discard(metric)
                    if self.metrics["logical_stage_calls"] < self.planned_logical_calls:
                        self._reached.discard("logical_stage_calls")
                    self._persist_locked()
            else:
                for metric, amount in amounts.items():
                    if metric not in self.metrics:
                        raise BudgetError(f"unknown metric: {metric}")
                    if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
                        raise BudgetError(f"invalid release amount for {metric}")
                    if amount > self.metrics[metric]:
                        raise BudgetError(
                            f"cannot release {amount} of {metric}: only {self.metrics[metric]} reserved"
                        )
                for metric, amount in amounts.items():
                    self.metrics[metric] -= amount

    def _release_stream_locked(self, amounts: dict[str, int]) -> None:
        """Append a BUDGET_RELEASED fact after proving the amount is held."""
        from ..runtime.events import append_locked, read_recover_locked
        from ..runtime.locks import StreamWriteLock

        with StreamWriteLock(self._run_stream):
            view = read_recover_locked(
                self._run_stream,
                run_id=str(self._plan_metadata.get("run_id") or "") or None,
            )
            plan = ensure_plan_locked(
                view,
                ledger=self,
                run_id=str(self._plan_metadata.get("run_id") or view.stream_id),
                strategy=self._plan_metadata.get("strategy"),
                config_fingerprint=self._plan_metadata.get("config_fingerprint"),
                role_plan=self._plan_metadata.get("role_plan"),
            )
            self._apply_plan(plan)
            usage, _ = project_usage(view.records, plan.get("opening_usage"))
            for metric, amount in amounts.items():
                if metric not in METRICS:
                    raise BudgetError(f"unknown metric: {metric}")
                if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
                    raise BudgetError(f"invalid release amount for {metric}")
                if amount > usage.get(metric, 0):
                    raise BudgetError(
                        f"cannot release {amount} of {metric}: only {usage.get(metric, 0)} reserved"
                    )
            append_locked(
                view,
                RELEASE_KIND,
                {"amounts": dict(amounts), "reason": self._plan_metadata.get("release_reason")},
                idempotency_key=f"budget-release:{plan.get('run_id')}:{uuid.uuid4().hex}",
                visibility="private",
            )
            usage, reached = project_usage(view.records, plan.get("opening_usage"))
            self._sync_from_usage(plan, usage, reached)

    def mark_reached(self, metric: str) -> None:
        """Persist an OBSERVED over-cap fact without charging a unit.

        Finalization no longer charges workers (they reserved before launch),
        but a run whose observed CLI count exceeds the plan must still leave the
        durable ``reached`` marker the event/usage record is derived from.
        """
        with self._lock:
            if metric not in self.metrics:
                raise BudgetError(f"unknown metric: {metric}")
            if self._run_stream is not None:
                from ..runtime.events import append_locked, read_recover_locked
                from ..runtime.locks import StreamWriteLock

                with StreamWriteLock(self._run_stream):
                    view = read_recover_locked(
                        self._run_stream,
                        run_id=str(self._plan_metadata.get("run_id") or "") or None,
                    )
                    plan = ensure_plan_locked(
                        view,
                        ledger=self,
                        run_id=str(self._plan_metadata.get("run_id") or view.stream_id),
                        strategy=self._plan_metadata.get("strategy"),
                        config_fingerprint=self._plan_metadata.get("config_fingerprint"),
                        role_plan=self._plan_metadata.get("role_plan"),
                    )
                    self._apply_plan(plan)
                    append_locked(
                        view,
                        MARK_KIND,
                        {"metric": metric},
                        idempotency_key=f"budget-reached:{plan.get('run_id')}:{metric}",
                        visibility="private",
                    )
                    usage, reached = project_usage(view.records, plan.get("opening_usage"))
                    self._sync_from_usage(plan, usage, reached)
                return
            if self._ledger_path is None:
                self._reached.add(metric)
                return
            from ..runtime.locks import StreamWriteLock

            with StreamWriteLock(self._ledger_path):
                self._reload_locked()
                self._reached.add(metric)
                self._persist_locked()

    def budget_reached(self, metric: str) -> bool:
        # Stream-bound ledgers derive this from the authoritative projection so
        # a second process's reservation is visible immediately.
        if self._run_stream is not None:
            try:
                from ..runtime.events import replay

                records = replay(self._run_stream)
                plan = find_plan(records)
                if plan is not None:
                    self._apply_plan(plan)
                    usage, reached = project_usage(records, plan.get("opening_usage"))
                    reached = set(plan.get("opening_reached") or []) | reached
                    if usage.get("logical_stage_calls", 0) >= self.planned_logical_calls:
                        reached.add("logical_stage_calls")
                    self.metrics = {name: int(usage.get(name, 0)) for name in METRICS}
                    self._reached = reached
            except Exception:
                # An unreadable authoritative stream means the remaining budget
                # is unprovable: fail closed.
                return True
        # Only logical stage calls are planned-budgeted; other metrics are
        # capped observations, not planned budgets.
        if metric == "logical_stage_calls":
            return metric in self._reached or self.metrics[metric] >= self.planned_logical_calls
        cap = self.metric_caps.get(metric)
        return cap is not None and metric in self._reached

    def wall_reached(self) -> bool:
        """Wall-clock budget (spec line 20): elapsed seconds vs the FROZEN plan.

        R09: the shared ledger persists the start time so a second process
        keeps measuring against the SAME wall clock, never a fresh one.
        RC02: when a run stream is bound, the deadline comes from the frozen
        BUDGET_PLAN_FROZEN event — a later config edit can never extend it.
        """
        if self._run_stream is not None:
            try:
                from ..runtime.events import replay

                plan = find_plan(replay(self._run_stream))
                if plan is not None:
                    return remaining_seconds(plan) <= 0.0
            except Exception:
                return True  # unprovable remaining time: fail closed
        started = self._started_at
        if self._ledger_path is not None:
            try:
                data = json.loads(self._ledger_path.read_text(encoding="utf-8"))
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
        if self._run_stream is not None and cap_delta:
            raise BudgetError(
                "a frozen run budget plan cannot be expanded in place; "
                "create a new explicitly authorized run"
            )
        if cap_delta > 0:
            self.hard_cap += cap_delta
            for key, cap in self.metric_caps.items():
                if cap is not None:
                    self.metric_caps[key] = cap + cap_delta
            self._reached.discard("logical_stage_calls")
        self._continuations.append({"reason": "continuation", "authorized": True, "ref": authorization_ref})


def budget_reached(ledger: BudgetLedger, metric: str) -> bool:
    return ledger.budget_reached(metric)
