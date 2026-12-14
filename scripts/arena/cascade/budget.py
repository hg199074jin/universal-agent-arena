"""Multi-dimensional per-(provider, account_window, unit) budget accounting & concurrency protection (P0-01)."""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator


class UnitMismatchError(ValueError):
    """Raised when attempting to add measurements with incompatible quota/currency units."""


@dataclass
class UsageMeasurement:
    """Single attempt's accounting record preserving unit isolation and basis transparency."""

    provider: str
    account_window: str
    unit: str
    amount: float | None  # None when unknown; never coerced silently to 0.0 for basis="unknown"
    basis: str  # "actual" | "estimated" | "unknown"
    requests_count: int = 1
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    provider_reported_cost: float | None = None
    overrun_risk_note: str = ""

    def total_tokens(self) -> int:
        return int(self.prompt_tokens) + int(self.completion_tokens) + int(self.reasoning_tokens)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BudgetPolicy:
    """Hard execution limits and conservative reservation bounds across dimensions."""

    max_requests: int | None = None
    max_total_tokens: int | None = None
    max_task_elapsed_s: float = 300.0
    # Keyed by "<provider>:<account_window>" e.g. {"workbuddy:credits": 50.0, "zhipu:5h": 15.0}
    per_window_caps: dict[str, float] = field(default_factory=dict)
    # Conservative pre-reservation amount charged on in-flight start & retained on crash/timeout/unknown
    per_window_conservative_reserve: dict[str, float] = field(default_factory=dict)
    stop_when_zhipu_5h_remaining_below_pct: float = 15.0
    stop_when_opencode_month_remaining_below_pct: float = 15.0
    allow_unknown_basis: bool = False
    max_possible_overrun_note: str = (
        "Upstream quotas without hard gateway pre-auth settle asynchronously; conservative pre-reservation caps single in-flight overrun."
    )

    def window_key(self, provider: str, account_window: str) -> str:
        return f"{provider}:{account_window}"

    def cap_for(self, provider: str, account_window: str) -> float | None:
        wk = self.window_key(provider, account_window)
        if wk in self.per_window_caps:
            return float(self.per_window_caps[wk])
        if provider in self.per_window_caps:
            return float(self.per_window_caps[provider])
        return None

    def reserve_for(self, provider: str, account_window: str, fallback: float = 0.0) -> float:
        wk = self.window_key(provider, account_window)
        if wk in self.per_window_conservative_reserve:
            return float(self.per_window_conservative_reserve[wk])
        if provider in self.per_window_conservative_reserve:
            return float(self.per_window_conservative_reserve[provider])
        return float(fallback)


@dataclass
class ProviderUsageBucket:
    """Homogeneous usage bucket for a single (provider, account_window, unit)."""

    provider: str
    account_window: str
    unit: str
    actual_amount: float = 0.0
    estimated_amount: float = 0.0
    reserved_amount: float = 0.0
    unknown_events: int = 0
    requests_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0

    @property
    def known_committed_amount(self) -> float:
        return round(self.actual_amount + self.estimated_amount + self.reserved_amount, 6)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens + self.reasoning_tokens

    def add(self, m: UsageMeasurement) -> None:
        if m.provider != self.provider or m.account_window != self.account_window or m.unit != self.unit:
            raise UnitMismatchError(
                f"Cannot combine ({m.provider}, {m.account_window}, {m.unit}) into "
                f"({self.provider}, {self.account_window}, {self.unit})"
            )
        if m.basis == "unknown" or m.amount is None:
            self.unknown_events += 1
        elif m.basis == "actual":
            self.actual_amount = round(self.actual_amount + float(m.amount), 6)
        elif m.basis == "estimated":
            self.estimated_amount = round(self.estimated_amount + float(m.amount), 6)
        else:
            raise ValueError(f"Unknown usage basis: {m.basis}")
        self.requests_count += int(m.requests_count or 0)
        self.prompt_tokens += int(m.prompt_tokens or 0)
        self.completion_tokens += int(m.completion_tokens or 0)
        self.reasoning_tokens += int(m.reasoning_tokens or 0)
        self.cached_tokens += int(m.cached_tokens or 0)
        self.cache_write_tokens += int(m.cache_write_tokens or 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "known_committed_amount": self.known_committed_amount,
            "total_tokens": self.total_tokens,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ProviderUsageBucket:
        return cls(
            provider=str(data["provider"]),
            account_window=str(data["account_window"]),
            unit=str(data["unit"]),
            actual_amount=float(data.get("actual_amount") or 0.0),
            estimated_amount=float(data.get("estimated_amount") or 0.0),
            reserved_amount=float(data.get("reserved_amount") or 0.0),
            unknown_events=int(data.get("unknown_events") or 0),
            requests_count=int(data.get("requests_count") or 0),
            prompt_tokens=int(data.get("prompt_tokens") or 0),
            completion_tokens=int(data.get("completion_tokens") or 0),
            reasoning_tokens=int(data.get("reasoning_tokens") or 0),
            cached_tokens=int(data.get("cached_tokens") or 0),
            cache_write_tokens=int(data.get("cache_write_tokens") or 0),
        )


class AccountWindowLedger:
    """Multi-dimensional accounting ledger preserving provider/window/unit boundaries."""

    def __init__(self, buckets: dict[str, ProviderUsageBucket] | None = None) -> None:
        self.buckets: dict[str, ProviderUsageBucket] = dict(buckets or {})

    @staticmethod
    def key_for(provider: str, account_window: str) -> str:
        return f"{provider}:{account_window}"

    def record(self, m: UsageMeasurement) -> ProviderUsageBucket:
        k = self.key_for(m.provider, m.account_window)
        existing = self.buckets.get(k)
        if existing is None:
            existing = ProviderUsageBucket(provider=m.provider, account_window=m.account_window, unit=m.unit)
            self.buckets[k] = existing
        elif existing.unit != m.unit:
            raise UnitMismatchError(
                f"Incompatible unit {m.unit!r} for window {k}; existing unit is {existing.unit!r}"
            )
        existing.add(m)
        return existing

    def total_requests(self) -> int:
        return sum(b.requests_count for b in self.buckets.values())

    def total_tokens(self) -> int:
        return sum(b.total_tokens for b in self.buckets.values())

    def has_unknown(self) -> bool:
        return any(b.unknown_events > 0 or b.unit == "unknown" for b in self.buckets.values())

    def window_committed(self, provider: str, account_window: str) -> float:
        b = self.buckets.get(self.key_for(provider, account_window))
        return b.known_committed_amount if b else 0.0

    def distinct_units(self) -> set[str]:
        return {b.unit for b in self.buckets.values()}

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_requests": self.total_requests(),
            "total_tokens": self.total_tokens(),
            "has_unknown": self.has_unknown(),
            "distinct_units": sorted(self.distinct_units()),
            "windows": {k: b.to_dict() for k, b in sorted(self.buckets.items())},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> AccountWindowLedger:
        if not isinstance(data, dict):
            return cls()
        raw_win = data.get("windows") or {}
        buckets = {
            k: ProviderUsageBucket.from_dict(v)
            for k, v in raw_win.items()
            if isinstance(v, dict) and v.get("provider")
        }
        return cls(buckets=buckets)


def sum_homogeneous_measurements(measurements: list[UsageMeasurement]) -> float:
    """Strictly sum only measurements sharing identical unit & window; raise UnitMismatchError otherwise."""
    if not measurements:
        return 0.0
    ref_unit = measurements[0].unit
    if ref_unit == "unknown":
        raise UnitMismatchError("Cannot sum unknown-unit measurements cleanly")
    total = 0.0
    for m in measurements:
        if m.unit != ref_unit:
            raise UnitMismatchError(f"Mixed units forbidden: {ref_unit!r} vs {m.unit!r}")
        if m.basis == "unknown" or m.amount is None:
            raise UnitMismatchError(f"Cannot sum unknown amount in unit {m.unit!r}")
        total += float(m.amount)
    return round(total, 6)


class SharedBudgetCoordinator:
    """File-locked cross-process shared budget coordinator preventing concurrent overruns (P0-01)."""

    def __init__(self, budget_file: Path | str, lock_timeout_s: float = 10.0) -> None:
        self.budget_path = Path(budget_file)
        self.budget_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.budget_path.with_suffix(".lock")
        self.lock_timeout_s = lock_timeout_s

    @contextmanager
    def _locked(self) -> Iterator[None]:
        deadline = time.monotonic() + self.lock_timeout_s
        acquired = False
        while time.monotonic() < deadline:
            try:
                fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_RDWR)
                try:
                    os.write(fd, f"{os.getpid()}".encode("ascii"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except (FileExistsError, PermissionError):
                try:
                    if self.lock_path.exists() and (time.time() - self.lock_path.stat().st_mtime) > 60.0:
                        self.lock_path.unlink(missing_ok=True)
                        continue
                except OSError:
                    pass
                time.sleep(0.01)
        if not acquired:
            raise TimeoutError(f"SharedBudgetCoordinator lock timeout: {self.lock_path}")
        try:
            yield
        finally:
            try:
                self.lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _read_state_unlocked(self) -> dict[str, Any]:
        if not self.budget_path.exists():
            return {"windows": {}, "inflight": {}, "total_requests": 0, "total_tokens": 0}
        raw = json.loads(self.budget_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Corrupt shared budget state: {self.budget_path}")
        raw.setdefault("windows", {})
        raw.setdefault("inflight", {})
        raw.setdefault("total_requests", 0)
        raw.setdefault("total_tokens", 0)
        return raw

    def _write_state_unlocked(self, state: dict[str, Any]) -> None:
        tmp = self.budget_path.with_name(f"{self.budget_path.name}.{os.getpid()}.{time.monotonic_ns()}.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.budget_path)

    def try_reserve(
        self,
        *,
        task_id: str,
        attempt_id: str,
        provider: str,
        account_window: str,
        unit: str,
        reserve_amount: float,
        policy: BudgetPolicy,
        estimated_requests: int = 1,
        estimated_tokens: int = 0,
    ) -> tuple[bool, str]:
        if reserve_amount < 0:
            return False, "negative_reserve_invalid"
        wk = policy.window_key(provider, account_window)
        with self._locked():
            state = self._read_state_unlocked()
            ledger = AccountWindowLedger.from_dict(state)
            inflight: dict[str, Any] = state["inflight"]
            inflight_reqs = sum(int(r.get("estimated_requests") or 1) for r in inflight.values())
            inflight_toks = sum(int(r.get("estimated_tokens") or 0) for r in inflight.values())

            if policy.max_requests is not None:
                if ledger.total_requests() + inflight_reqs + estimated_requests > policy.max_requests:
                    return False, (
                        f"shared_max_requests_exceeded:{ledger.total_requests()}+{inflight_reqs}+{estimated_requests}>{policy.max_requests}"
                    )
            if policy.max_total_tokens is not None and estimated_tokens > 0:
                if ledger.total_tokens() + inflight_toks + estimated_tokens > policy.max_total_tokens:
                    return False, (
                        f"shared_max_tokens_exceeded:{ledger.total_tokens()}+{inflight_toks}+{estimated_tokens}>{policy.max_total_tokens}"
                    )

            bucket = ledger.buckets.get(wk)
            if bucket and bucket.unit != unit:
                raise UnitMismatchError(f"Shared bucket unit mismatch on {wk}: {bucket.unit!r} vs {unit!r}")

            committed = bucket.known_committed_amount if bucket else 0.0
            inflight_win = sum(
                float(r.get("reserve_amount") or 0.0) for r in inflight.values() if r.get("window_key") == wk
            )
            cap = policy.cap_for(provider, account_window)
            if cap is not None and (committed + inflight_win + reserve_amount) > cap + 1e-9:
                return False, (
                    f"shared_window_cap_exceeded:{wk}:committed={committed}+inflight={inflight_win}+next={reserve_amount}>{cap}"
                )

            if bucket is None:
                bucket = ProviderUsageBucket(provider=provider, account_window=account_window, unit=unit)
                ledger.buckets[wk] = bucket
            bucket.reserved_amount = round(bucket.reserved_amount + reserve_amount, 6)
            inflight[f"{task_id}:{attempt_id}"] = {
                "task_id": task_id,
                "attempt_id": attempt_id,
                "window_key": wk,
                "unit": unit,
                "reserve_amount": reserve_amount,
                "estimated_requests": estimated_requests,
                "estimated_tokens": estimated_tokens,
                "reserved_at": datetime.now(timezone.utc).isoformat(),
            }
            out = ledger.to_dict()
            out["inflight"] = inflight
            self._write_state_unlocked(out)
            return True, "reserved"

    def settle_attempt(
        self,
        *,
        task_id: str,
        attempt_id: str,
        measurement: UsageMeasurement,
        interrupted_or_crashed: bool = False,
    ) -> dict[str, Any]:
        """Settle reservation after execution; NEVER zeroes spend on crash, timeout, or unknown."""
        res_key = f"{task_id}:{attempt_id}"
        with self._locked():
            state = self._read_state_unlocked()
            ledger = AccountWindowLedger.from_dict(state)
            inflight: dict[str, Any] = state["inflight"]
            res = inflight.pop(res_key, None) or {}
            wk = ledger.key_for(measurement.provider, measurement.account_window)
            bucket = ledger.buckets.get(wk)
            if bucket is None:
                bucket = ProviderUsageBucket(
                    provider=measurement.provider,
                    account_window=measurement.account_window,
                    unit=measurement.unit,
                )
                ledger.buckets[wk] = bucket
            reserved = float(res.get("reserve_amount") or 0.0)
            bucket.reserved_amount = round(max(0.0, bucket.reserved_amount - reserved), 6)

            settled_m = measurement
            if interrupted_or_crashed or measurement.basis == "unknown" or measurement.amount is None:
                # Conservative rule: retain at least reserved_amount as estimated spend when unknown/crashed/interrupted
                retained = max(float(measurement.amount or 0.0), reserved)
                if retained > 0.0:
                    est_m = UsageMeasurement(
                        provider=measurement.provider,
                        account_window=measurement.account_window,
                        unit=measurement.unit if measurement.unit != "unknown" else str(res.get("unit") or "unknown"),
                        amount=retained,
                        basis="estimated",
                        requests_count=max(1, int(measurement.requests_count or 1)),
                        prompt_tokens=measurement.prompt_tokens,
                        completion_tokens=measurement.completion_tokens,
                        reasoning_tokens=measurement.reasoning_tokens,
                        cached_tokens=measurement.cached_tokens,
                        cache_write_tokens=measurement.cache_write_tokens,
                        provider_reported_cost=measurement.provider_reported_cost,
                        overrun_risk_note=measurement.overrun_risk_note or "conservative_reserve_retained_on_unknown_or_crash",
                    )
                    if est_m.unit == bucket.unit:
                        bucket.add(est_m)
                if measurement.basis == "unknown" or measurement.amount is None:
                    bucket.unknown_events += 1
            else:
                bucket.add(settled_m)

            out = ledger.to_dict()
            out["inflight"] = inflight
            self._write_state_unlocked(out)
            return out

    def snapshot(self) -> dict[str, Any]:
        with self._locked():
            return self._read_state_unlocked()


def parse_usage_timestamp_s(t_val: Any) -> float | None:
    if isinstance(t_val, (int, float)):
        return float(t_val) / 1000.0 if float(t_val) > 1e12 else float(t_val)
    if isinstance(t_val, str) and t_val.strip():
        s = t_val.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            return datetime.fromisoformat(s).timestamp()
        except ValueError:
            # Handle >6 fractional second digits (e.g. 7-digit Windows nanoseconds .3852954+08:00)
            import re
            s2 = re.sub(r"(\.\d{6})\d+", r"\1", s)
            try:
                return datetime.fromisoformat(s2).timestamp()
            except ValueError:
                return None
    return None


def correlate_magpie_usage_jsonl(
    model_id: str,
    start_epoch_s: float,
    end_epoch_s: float,
    usage_path: Path | None = None,
) -> dict[str, Any]:
    """Read Magpie usage.jsonl rows matching `model_id` in [start_epoch_s, end_epoch_s] without secrets."""
    up = usage_path or (Path.home() / ".config" / "magpie" / "usage.jsonl")
    if not up.exists():
        return {"matched_requests": 0, "basis": "unknown"}
    target_bare = model_id.split("#", 1)[0]
    reqs = 0
    in_tok = 0
    out_tok = 0
    cache_read = 0
    cache_write = 0
    try:
        lines = up.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
    except OSError:
        return {"matched_requests": 0, "basis": "unknown"}

    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        try:
            row = json.loads(s)
        except json.JSONDecodeError:
            continue
        ts_s = parse_usage_timestamp_s(row.get("t"))
        if ts_s is None or ts_s < start_epoch_s - 2.0 or ts_s > end_epoch_s + 2.0:
            continue
        row_req = str(row.get("req") or "")
        row_prov = str(row.get("provider") or "")
        row_model = str(row.get("model") or "")
        joined = f"{row_prov}/{row_model}" if row_prov and row_model else row_model
        candidates = {row_req, joined, row_model}
        if model_id not in candidates and target_bare not in candidates:
            continue
        reqs += int(row_req) if row_req.isdigit() else 1
        in_tok += int(row.get("in") or 0)
        out_tok += int(row.get("out") or 0)
        cache_read += int(row.get("cache_read") or 0)
        cache_write += int(row.get("cache_write") or 0)

    if reqs == 0:
        return {"matched_requests": 0, "basis": "unknown"}
    return {
        "matched_requests": reqs,
        "prompt_tokens": in_tok,
        "completion_tokens": out_tok,
        "cached_tokens": cache_read,
        "cache_write_tokens": cache_write,
        "basis": "actual",
    }
