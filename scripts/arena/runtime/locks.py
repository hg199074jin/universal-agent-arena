"""Companion lock for authoritative streams (ADR-001, R15).

One persistent companion lock file per stream (``<stream>.lock``) guarded by
OS-level locks (POSIX flock / Windows msvcrt.locking). The data file itself is
never locked. Readers pin the committed byte boundary while holding the SAME
lock as appenders (short hold), so reads never span an in-flight append.

The lock file persists after release: no unlink races, no mtime-based
reclaiming. If a process dies, the OS releases its lock; a waiter proceeds.
Owner metadata (pid/start token/nonce) is written for diagnostics only.
"""
from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

from ..process import pid_start_token

if os.name == "nt":  # pragma: no cover - exercised on Windows only
    import msvcrt

    def _try_lock(fd: int) -> bool:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            return False

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class LockTimeout(RuntimeError):
    pass


class _CompanionLock:
    def __init__(self, stream: Path, timeout: float):
        self.stream = stream
        self.timeout = timeout
        self._fd: int | None = None

    def lock_path(self) -> Path:
        return self.stream.with_name(self.stream.name + ".lock")

    def acquire(self) -> None:
        path = self.lock_path()
        # Locking a delivery/decision stream must not create its parent with a
        # world-traversable default mode (reviewer P2-E).
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.name == "nt" and os.fstat(fd).st_size == 0:  # pragma: no cover
                try:
                    os.write(fd, b"0")  # locking needs a byte on Windows
                except OSError:
                    # Another handle already owns byte 0 and truncated the file
                    # to zero in between (ERROR_LOCK_VIOLATION surfaces as
                    # PermissionError). The byte is only a convenience: the lock
                    # below is what serializes, and the owner writes its
                    # metadata as soon as it holds the lock.
                    pass
            deadline = time.monotonic() + self.timeout
            while True:
                if _try_lock(fd):
                    break
                if time.monotonic() > deadline:
                    raise LockTimeout(f"stream lock busy: {path}")
                time.sleep(0.02)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        self._write_metadata(fd)

    def _write_metadata(self, fd: int) -> None:
        payload = json.dumps(
            {
                "pid": os.getpid(),
                "start_token": pid_start_token(os.getpid()),
                "acquired_at": time.time(),
                "nonce": secrets.token_hex(8),
            }
        ).encode("utf-8")
        try:
            if os.name == "nt":  # pragma: no cover - Windows only
                # Never truncate to zero on Windows: a zero-length lock file
                # makes a concurrent waiter re-create byte 0 under our own byte
                # lock (ERROR_LOCK_VIOLATION). A fixed-width record keeps the
                # file non-empty for its whole lifetime.
                payload = payload[:255].ljust(256, b" ")
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, payload)
            if os.fstat(fd).st_size > len(payload):
                os.ftruncate(fd, len(payload))
        except OSError:
            pass  # diagnostics only

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            _unlock(self._fd)
        except OSError:
            pass
        os.close(self._fd)
        self._fd = None


class StreamWriteLock:
    """Exclusive append lock. Serialized with ReadBoundary on the same file."""

    def __init__(self, stream: Path, timeout: float = 30.0):
        self._companion = _CompanionLock(stream, timeout)

    def __enter__(self) -> StreamWriteLock:
        self._companion.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self._companion.release()


class ReadBoundary:
    """Pins the committed byte boundary and HOLDS the companion lock until exit.

    CR-06 (audit CR-006): the bounded prefix read must happen while the same
    lock as appenders/recoverers is held, or a concurrent in-place truncation
    can race the read and a reader can observe a half-truncated stream. The
    lock is short-held (read a bounded prefix, then release) — never spanned
    across model calls or subprocess waits.
    """

    def __init__(self, stream: Path, timeout: float = 10.0):
        self.stream = stream
        self._companion = _CompanionLock(stream, timeout)
        self.committed_bytes = 0

    def __enter__(self) -> ReadBoundary:
        self._companion.acquire()
        try:
            if self.stream.exists():
                self.committed_bytes = self._committed_size()
        except BaseException:
            self._companion.release()
            raise
        return self

    def _committed_size(self) -> int:
        with self.stream.open("rb") as handle:
            data = handle.read()
        end = data.rfind(b"\n")
        return end + 1 if end >= 0 else 0

    def __exit__(self, *exc) -> None:
        self._companion.release()
