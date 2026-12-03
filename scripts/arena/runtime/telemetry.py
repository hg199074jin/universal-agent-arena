"""High-frequency telemetry track (R13): non-authoritative by design.

Telemetry may be lost, sampled or truncated. It never carries durable seq,
never enters the fsync main chain, and cannot authorize cleanup, budget
release or replay. Only bounded summaries reach the authoritative stream.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

_FLUSH_EVERY = 64  # buffered appends; loss after crash is acceptable


class TelemetryStore:
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.path = run_dir / "telemetry.jsonl"
        self._buffer: list[str] = []
        self._writes = 0
        run_dir.mkdir(parents=True, exist_ok=True)

    def record(self, *, slot: str, kind: str, summary: str, attempt_id: str | None = None) -> None:
        line = json.dumps(
            {
                "run_id": self.run_dir.name,
                "slot": slot,
                "attempt_id": attempt_id,
                "kind": kind,
                "observed_at": time.time(),
                "summary": summary[:512],  # bounded
            },
            ensure_ascii=False,
        )
        self._buffer.append(line + "\n")
        self._writes += 1
        if len(self._buffer) >= _FLUSH_EVERY:
            self.flush()

    def flush(self) -> None:
        if not self._buffer:
            return
        with self.path.open("ab") as handle:
            handle.write("".join(self._buffer).encode("utf-8"))
            # Deliberately NOT fsynced: recent telemetry may be lost on crash.
        self._buffer = []

    def close(self) -> None:
        self.flush()

    @property
    def write_count(self) -> int:
        return self._writes

    def read_all(self) -> list[dict]:
        self.flush()
        if not self.path.exists():
            return []
        records = []
        for raw in self.path.read_text(errors="replace").splitlines():
            if raw.strip():
                records.append(json.loads(raw))
        return records


def record_summary(stream: Path, *, run_id: str, slot: str, attempts: int, duration_seconds: float) -> dict:
    """A bounded business fact enters the authoritative main chain."""
    from .events import append

    return append(
        stream,
        "TELEMETRY_SUMMARY",
        {
            "run_id": run_id,
            "slot": slot,
            "attempts": attempts,
            "duration_seconds": round(duration_seconds, 3),
        },
        stream_id=run_id,
        run_id=run_id,
        visibility="public",
    )
