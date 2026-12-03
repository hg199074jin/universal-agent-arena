"""Companion lock for authoritative streams (ADR-001, R15).

Locks are companion files (``<stream>.write.lock``), never the data file.
Short-lived: released as soon as the committed byte boundary is determined.
Stale locks (older than timeout, owner process gone) are reclaimable.
"""
from __future__ import annotations

import os
import time
from pathlib import Path


class LockTimeout(RuntimeError):
    pass


class _LockHandle:
    def __init__(self, path: Path, fd: int):
        self.path = path
        self._fd = fd

    def release(self) -> None:
        try:
            os.close(self._fd)
        except OSError:
            pass
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


def _try_create(path: Path) -> int | None:
    try:
        return os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return None


def _stale(path: Path, timeout: float) -> bool:
    try:
        age = time.time() - path.stat().st_mtime
    except FileNotFoundError:
        return False
    return age > timeout


class StreamWriteLock:
    """Exclusive append lock for one stream. Blocks until acquired or timeout."""

    def __init__(self, stream: Path, timeout: float = 30.0):
        self.stream = stream
        self.timeout = timeout
        self._handle: _LockHandle | None = None

    def __enter__(self) -> StreamWriteLock:
        lock_path = self.stream.with_name(self.stream.name + ".write.lock")
        deadline = time.monotonic() + self.timeout
        while True:
            fd = _try_create(lock_path)
            if fd is not None:
                self._handle = _LockHandle(lock_path, fd)
                return self
            if _stale(lock_path, self.timeout):
                # Owner is gone: reclaim and retry creation.
                try:
                    lock_path.unlink()
                except FileNotFoundError:
                    pass
                continue
            if time.monotonic() > deadline:
                raise LockTimeout(f"stream lock busy: {lock_path}")
            time.sleep(0.05)

    def __exit__(self, *exc) -> None:
        if self._handle is not None:
            self._handle.release()
            self._handle = None


class ReadBoundary:
    """Short lock: pins the committed byte boundary, then releases.

    Readers take this, read only complete LF-terminated lines, then release;
    writers may proceed once the reader released the lock.
    """

    def __init__(self, stream: Path, timeout: float = 10.0):
        self.stream = stream
        self.timeout = timeout
        self._handle: _LockHandle | None = None
        self.committed_bytes = 0

    def __enter__(self) -> ReadBoundary:
        lock_path = self.stream.with_name(self.stream.name + ".read.lock")
        deadline = time.monotonic() + self.timeout
        while True:
            fd = _try_create(lock_path)
            if fd is not None:
                self._handle = _LockHandle(lock_path, fd)
                break
            if _stale(lock_path, self.timeout):
                try:
                    lock_path.unlink()
                except FileNotFoundError:
                    pass
                continue
            if time.monotonic() > deadline:
                raise LockTimeout(f"read lock busy: {lock_path}")
            time.sleep(0.05)
        if self.stream.exists():
            self.committed_bytes = self._committed_size()
        return self

    def _committed_size(self) -> int:
        with self.stream.open("rb") as handle:
            data = handle.read()
        complete = data.count(b"\n")
        end = data.rfind(b"\n")
        return end + 1 if end >= 0 else 0

    def __exit__(self, *exc) -> None:
        if self._handle is not None:
            self._handle.release()
            self._handle = None
