from __future__ import annotations

import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def default_usage_path() -> Path:
    override = os.environ.get("MAGPIE_USAGE_PATH")
    return Path(override) if override else Path.home() / ".config" / "magpie" / "usage.jsonl"


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if value >= 0 and math.isfinite(value) else None


def _timestamp(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def correlate_magpie_usage(
    session_id: str | None,
    *,
    usage_path: str | Path | None = None,
    started_at: float | None = None,
    finished_at: float | None = None,
    skew_seconds: float = 5.0,
) -> dict[str, Any]:
    """Read-only session attribution; zero/ambiguous matches stay unknown."""
    if not session_id:
        return {"status": "unknown", "reason": "session_id_missing", "request_count": 0}
    path = Path(usage_path) if usage_path else default_usage_path()
    if not path.exists():
        return {"status": "unknown", "reason": "usage_log_missing", "request_count": 0}
    rows: list[dict] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            for line in handle:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(row, dict) or row.get("session") != session_id:
                    continue
                if started_at is not None or finished_at is not None:
                    stamp = _timestamp(row.get("t"))
                    if stamp is None:
                        continue
                    if started_at is not None and stamp < started_at - skew_seconds:
                        continue
                    if finished_at is not None and stamp > finished_at + skew_seconds:
                        continue
                rows.append(row)
    except OSError as exc:
        return {"status": "unknown", "reason": f"usage_log_unreadable: {exc}", "request_count": 0}
    if not rows:
        return {"status": "unknown", "reason": "session_not_found_in_window", "request_count": 0}

    def total_if_known(key: str) -> int | float | None:
        values = [_number(row.get(key)) for row in rows]
        return None if any(value is None for value in values) else sum(values)

    def non_empty(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    asked = sorted({
        row["asked_effort"].strip()
        for row in rows
        if non_empty(row.get("asked_effort"))
    })
    effort_values = [
        row["effort"].strip() if non_empty(row.get("effort")) else None
        for row in rows
    ]
    model_values = [
        (row["served"].strip() if non_empty(row.get("served")) else row["model"].strip())
        if non_empty(row.get("served")) or non_empty(row.get("model"))
        else None
        for row in rows
    ]
    served = sorted({value for value in effort_values if value is not None})
    models = sorted({value for value in model_values if value is not None})
    return {
        "status": "matched",
        "reason": None,
        "request_count": len(rows),
        "asked_efforts": asked,
        "served_efforts": served,
        "efforts_complete": all(value is not None for value in effort_values),
        "models_complete": all(value is not None for value in model_values),
        "models": models,
        "input_tokens": total_if_known("in"),
        "output_tokens": total_if_known("out"),
        "cache_read_tokens": total_if_known("cache_read"),
        "first_time": min(str(row.get("t")) for row in rows),
        "last_time": max(str(row.get("t")) for row in rows),
    }
