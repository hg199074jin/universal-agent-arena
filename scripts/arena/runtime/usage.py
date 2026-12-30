"""C02: usage ledger — actual vs estimated, unknown never coerced to 0.

Append-only JSONL; every metric separated (C-T07). Unknown cost/tokens are
explicit null + warnings — never 0 (a 0 would fabricate billing).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

USAGE_SCHEMA_VERSION = "arena.runtime.usage/1.0"


def record_usage(
    run_dir: Path,
    *,
    run_id: str,
    strategy: str,
    scope: str,
    attempt_id: str,
    logical_stage_calls: int | None = None,
    api_requests: int | None = None,
    cli_invocations: int | None = None,
    turns_actual: int | None = None,
    turns_estimated: int | None = None,
    tokens_actual: int | None = None,
    tokens_estimated: int | None = None,
    tokens_status: str = "unknown",
    cost_actual_usd: float | None = None,
    cost_estimate_usd: float | None = None,
    cost_status: str = "unknown",
    billing_mode: str = "unknown",
    duration_seconds: float | None = None,
    concurrency: int | None = None,
    controllability: str = "observed_post_call",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """One usage record; unknown values stay null and raise warnings (C-T07)."""
    warnings: list[str] = []
    if tokens_actual is None and tokens_estimated is None:
        tokens_status = "unknown"
        warnings.append("token usage unknown — never recorded as 0")
    if cost_actual_usd is None and cost_estimate_usd is None:
        cost_status = "unknown"
        warnings.append("cost unknown — never recorded as 0 (subscription usage is not per-call billing)")
    if billing_mode == "unknown":
        warnings.append("billing_mode unknown — usage recorded without billing classification")
    if tokens_status not in {"actual", "estimated", "unknown"}:
        raise ValueError(f"invalid tokens_status: {tokens_status}")
    if cost_status not in {"actual", "estimated", "unknown"}:
        raise ValueError(f"invalid cost_status: {cost_status}")
    # CR-026: the status label must agree with the numbers it describes — a
    # record claiming "actual" without an actual value would fabricate
    # observability exactly like a coerced 0 would.
    if tokens_status == "actual" and tokens_actual is None:
        raise ValueError("tokens_status='actual' requires tokens_actual")
    if tokens_status == "estimated" and tokens_estimated is None:
        raise ValueError("tokens_status='estimated' requires tokens_estimated")
    if cost_status == "actual" and cost_actual_usd is None:
        raise ValueError("cost_status='actual' requires cost_actual_usd")
    if cost_status == "estimated" and cost_estimate_usd is None:
        raise ValueError("cost_status='estimated' requires cost_estimate_usd")
    record = {
        "schema_version": USAGE_SCHEMA_VERSION,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_id": run_id,
        "strategy": strategy,
        "scope": scope,
        "attempt_id": attempt_id,
        "logical_stage_calls": logical_stage_calls,
        "api_requests": api_requests,
        "cli_invocations": cli_invocations,
        "turns_actual": turns_actual,
        "turns_estimated": turns_estimated,
        "tokens_actual": tokens_actual,
        "tokens_estimated": tokens_estimated,
        "tokens_status": tokens_status,
        "cost_actual_usd": cost_actual_usd,
        "cost_estimate_usd": cost_estimate_usd,
        "cost_status": cost_status,
        "billing_mode": billing_mode,
        "duration_seconds": duration_seconds,
        "concurrency": concurrency,
        "controllability": controllability,
        "warnings": warnings,
    }
    if extra:
        record["extra"] = extra
    path = Path(run_dir) / "usage.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    # CR-026: serialize the append under the stream's companion lock so two
    # concurrent recorders cannot interleave half-written lines.
    from .locks import StreamWriteLock

    with StreamWriteLock(path):
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
    _emit_usage(run_dir, record)
    return record


def _emit_usage(run_dir: Path, record: dict[str, Any]) -> None:
    from .events import append as append_event

    append_event(
        Path(run_dir) / "events.jsonl",
        "USAGE_RECORDED",
        {
            "scope": record["scope"],
            "tokens_status": record["tokens_status"],
            "cost_status": record["cost_status"],
            "billing_mode": record["billing_mode"],
        },
        idempotency_key=f"usage:{record['run_id']}:{record['scope']}:{record['attempt_id']}",
        stream_id=record["run_id"],
        run_id=record["run_id"],
    )


def load_usage(run_dir: Path) -> list[dict[str, Any]]:
    path = Path(run_dir) / "usage.jsonl"
    if not path.exists():
        return []
    records = []
    # CR-026: split on "\n" only and skip a crash-torn tail line instead of
    # crashing every later reader of the ledger.
    for line in path.read_text(encoding="utf-8").split("\n"):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records
