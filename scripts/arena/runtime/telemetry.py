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
DEFAULT_MAX_BYTES = 8 * 1024 * 1024


class TelemetryStore:
    def __init__(self, run_dir: Path, max_bytes: int = DEFAULT_MAX_BYTES):
        self.run_dir = run_dir
        self.path = run_dir / "telemetry.jsonl"
        self.max_bytes = max_bytes
        self._buffer: list[str] = []
        self._buffered_bytes = 0
        self._writes = 0
        self._sealed = False
        self.dropped = 0
        run_dir.mkdir(parents=True, exist_ok=True)

    def _current_size(self) -> int:
        try:
            return self.path.stat().st_size
        except FileNotFoundError:
            return 0

    def record(self, *, slot: str, kind: str, summary: str, attempt_id: str | None = None) -> bool:
        if self._sealed:
            self.dropped += 1
            return False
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
        pending = len(line.encode("utf-8")) + 1
        if self._current_size() + self._buffered_bytes + pending > self.max_bytes:
            self._seal()
            return False
        self._buffer.append(line + "\n")
        self._buffered_bytes += pending
        self._writes += 1
        if len(self._buffer) >= _FLUSH_EVERY:
            self.flush()
        return True

    def _seal(self) -> None:
        """Stop appending; leave a visible truncation marker (never authoritative)."""
        self.flush()
        if not self._sealed:
            marker = json.dumps(
                {"kind": "TELEMETRY_TRUNCATED", "reason": "retention_limit", "limit_bytes": self.max_bytes}
            )
            with self.path.open("ab") as handle:
                handle.write((marker + "\n").encode("utf-8"))
            self._sealed = True
        self.dropped += 1

    def flush(self) -> None:
        if not self._buffer:
            return
        with self.path.open("ab") as handle:
            handle.write("".join(self._buffer).encode("utf-8"))
            # Deliberately NOT fsynced: recent telemetry may be lost on crash.
        self._buffer = []
        self._buffered_bytes = 0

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
        # CR-026: split on "\n" ONLY. str.splitlines() also breaks on Unicode
        # line separators (\u2028/\u0085 ...) that a summary may legitimately
        # contain, silently splitting one record into two corrupt halves; and
        # a crash-torn tail line is skipped instead of raising.
        for raw in self.path.read_text(errors="replace", encoding="utf-8").split("\n"):
            if not raw.strip():
                continue
            try:
                records.append(json.loads(raw))
            except json.JSONDecodeError:
                continue  # torn tail: telemetry is non-authoritative by design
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
