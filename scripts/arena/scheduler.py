from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .adapters.base import BaseAdapter
from .process import pid_start_token, terminate_process_group


@dataclass
class WorkerSpec:
    worker_id: str
    cwd: Path
    argv: list[str]
    env: dict[str, str]
    timeout: int
    adapter: BaseAdapter | None = None
    log_dir: Path | None = None
    pid_file: Path | None = None
    log_limit_bytes: int = 10 * 1024 * 1024
    log_tail_bytes: int = 64 * 1024
    # F-R05a: invoked immediately BEFORE Popen. A refusal (e.g. over-budget
    # reservation) must prevent the process from starting at all.
    on_launch: Callable[[], None] | None = None


def _enforce_log_limit(path: Path, limit: int) -> bool:
    """Write-side cap: keep at most `limit` bytes and append a truncation marker."""
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return False
    if size <= limit:
        return False
    with path.open("rb") as handle:
        head = handle.read(limit)
    marker = f"\n[ARENA_LOG_TRUNCATED original_bytes={size} kept_bytes={limit}]\n".encode()
    with path.open("wb") as handle:
        handle.write(head + marker)
        handle.flush()
        os.fsync(handle.fileno())
    return True


@dataclass
class WorkerResult:
    worker_id: str
    returncode: int | None
    status: str
    reason: str = ""
    stdout_tail: str = ""
    stderr_tail: str = ""
    stdout_bytes: int = 0
    stderr_bytes: int = 0
    elapsed_seconds: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    cleanup_verified: bool = True
    attempts: int = 1
    observed_concurrency: int = 1
    envelope: object | None = None
    log_paths: dict[str, str] = field(default_factory=dict)
    log_truncated: bool = False
    # A pre-launch reservation refusal is a policy outcome, not a process fact:
    # callers must not settle it as an external result or freeze the workspace.
    launch_refused: bool = False
    # NOTE: no `eligible` property here. The scheduler records raw process facts
    # (status/returncode/cleanup_verified); eligibility is computed once by
    # arena.eligibility.worker_eligible after schema/verification are known (B01).


def _script_fallback_argv(argv: list[str]) -> list[str] | None:
    """Wrap only Python script paths; never prepend an interpreter to .exe/.cmd or bare commands."""
    if argv and argv[0].lower().endswith((".py", ".pyw")):
        return [sys.executable, *argv]
    return None


def _read_tail(path: Path, limit: int) -> str:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - limit))
            return handle.read().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return ""


class _LogCapWatcher:
    """CR-026: enforce the log cap WHILE the worker runs, not only after it.

    The post-run ``_enforce_log_limit`` bounds the archived log, but a runaway
    child (e.g. a CLI that never stops logging) writes straight to its open
    file descriptor for up to ``timeout`` seconds (900s) — the disk fills long
    before the run ends. A daemon poller re-truncates both logs every couple
    of seconds, so the sustained size stays at the cap. A child writing after
    a truncation can still jump the size to its old offset once (append mode
    keeps its position); the next poll re-truncates it, which bounds total
    growth instead of preventing every transient overshoot.
    """

    def __init__(self, paths: tuple[Path, ...], limit: int, interval: float = 2.0):
        self._paths = paths
        self._limit = limit
        self._interval = interval
        self._stop = threading.Event()
        self.truncated = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._watch, name="arena-log-cap", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _watch(self) -> None:
        while not self._stop.wait(self._interval):
            for path in self._paths:
                try:
                    if _enforce_log_limit(path, self._limit):
                        self.truncated = True
                except OSError:
                    continue  # a transient stat/rewrite failure must not kill the watcher


class Scheduler:
    def __init__(self, max_concurrency: int):
        if not 1 <= max_concurrency <= 4:
            raise ValueError("max_concurrency must be between 1 and 4")
        self.max_concurrency = max_concurrency
        self._lock = threading.Lock()
        self._active = 0
        self._peak = 0

    def run(
        self,
        specs: list[WorkerSpec],
        on_update: Callable[[str, str], None] | None = None,
        on_result: Callable[[WorkerResult], None] | None = None,
    ) -> list[WorkerResult]:
        self._active = 0
        self._peak = 0
        with ThreadPoolExecutor(max_workers=self.max_concurrency) as pool:
            futures = {pool.submit(self._run_one, spec): spec for spec in specs}
            results = []
            for future in as_completed(futures):
                result = future.result()
                with self._lock:
                    result.observed_concurrency = self._peak
                results.append(result)
                if on_result:
                    on_result(result)
                if on_update:
                    on_update(result.worker_id, result.status)
        return sorted(results, key=lambda item: specs.index(next(spec for spec in specs if spec.worker_id == item.worker_id)))

    def _record_pid(self, path: Path, worker_id: str, pid: int, start_token: str) -> None:
        with self._lock:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                data = {}
            data[worker_id] = {"pid": pid, "start_token": start_token}
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)

    def _run_one(self, spec: WorkerSpec) -> WorkerResult:
        with self._lock:
            self._active += 1
            self._peak = max(self._peak, self._active)
        try:
            return self._run_one_inner(spec)
        except Exception as exc:  # noqa: BLE001 - CR-026: one crashing worker
            # must not lose its siblings: record the failure as the slot's
            # FAILED result instead of propagating out of the thread pool.
            return WorkerResult(
                worker_id=spec.worker_id,
                returncode=None,
                status="FAILED",
                reason=f"scheduler_error: {exc.__class__.__name__}: {exc}",
                elapsed_seconds=0.0,
                cleanup_verified=False,
            )
        finally:
            with self._lock:
                self._active -= 1

    def _run_one_inner(self, spec: WorkerSpec) -> WorkerResult:
        if spec.log_dir:
            spec.log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            stdout_path = spec.log_dir / "stdout.raw"
            stderr_path = spec.log_dir / "stderr.log"
        else:
            stdout_file = tempfile.NamedTemporaryFile(delete=False)
            stderr_file = tempfile.NamedTemporaryFile(delete=False)
            stdout_path = Path(stdout_file.name)
            stderr_path = Path(stderr_file.name)
            stdout_file.close()
            stderr_file.close()
        started = time.monotonic()
        started_at = time.time()
        status = "FAILED"
        reason = ""
        returncode = None
        cleanup_verified = True
        if spec.on_launch is not None:
            try:
                spec.on_launch()
            except Exception as exc:  # noqa: BLE001 - refusal is the contract
                # A refused launch starts no process, so nothing else will
                # ever write this log; record why the slot failed instead
                # of leaving an empty stderr next to a FAILED worker.
                try:
                    stderr_path.write_text(
                        "launch_refused: %s\n" % (exc,), encoding="utf-8"
                    )
                except OSError:
                    pass
                return WorkerResult(
                    worker_id=spec.worker_id,
                    returncode=None,
                    status="FAILED",
                    reason=f"launch_refused: {exc}",
                    elapsed_seconds=round(time.monotonic() - started, 3),
                    cleanup_verified=True,
                    log_paths={"stdout": str(stdout_path), "stderr": str(stderr_path)},
                    launch_refused=True,
                )
        with stdout_path.open("wb") as stdout_handle, stderr_path.open("wb") as stderr_handle:
            popen_kwargs = dict(
                cwd=spec.cwd,
                env=spec.env,
                stdin=subprocess.DEVNULL,
                stdout=stdout_handle,
                stderr=stderr_handle,
                start_new_session=True,
            )
            try:
                process = subprocess.Popen(spec.argv, **popen_kwargs)
            except OSError as exc:
                # Windows cannot execute Python scripts (shebang-less) directly; rerun them under this interpreter.
                fallback = _script_fallback_argv(spec.argv)
                if os.name == "nt" and getattr(exc, "winerror", None) == 193 and fallback is not None:
                    process = subprocess.Popen(fallback, **popen_kwargs)
                else:
                    raise
            start_token = pid_start_token(process.pid)
            if spec.pid_file is not None:
                self._record_pid(spec.pid_file, spec.worker_id, process.pid, start_token)
            # CR-026: cap the logs live while the child runs.
            watcher = _LogCapWatcher((stdout_path, stderr_path), spec.log_limit_bytes)
            watcher.start()
            timed_out = False
            try:
                returncode = process.wait(timeout=spec.timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                cleanup_verified = terminate_process_group(process.pid, reap=lambda: process.wait(timeout=1))
                returncode = process.poll()
            finally:
                watcher.stop()
        original_stdout_bytes = stdout_path.stat().st_size if stdout_path.exists() else 0
        original_stderr_bytes = stderr_path.stat().st_size if stderr_path.exists() else 0
        truncated = watcher.truncated
        truncated = _enforce_log_limit(stdout_path, spec.log_limit_bytes) or truncated
        truncated = _enforce_log_limit(stderr_path, spec.log_limit_bytes) or truncated
        stdout_text = _read_tail(stdout_path, spec.log_limit_bytes)
        stderr_text = _read_tail(stderr_path, spec.log_limit_bytes)
        envelope = None
        if spec.adapter is not None:
            envelope = spec.adapter.parse_output(stdout_text)
            status, reason = spec.adapter.classify_exit(returncode if returncode is not None else -1, envelope)
        else:
            if timed_out:
                status, reason = "TIMEOUT", "timeout"
            elif returncode != 0:
                status, reason = "FAILED", f"exit_{returncode}"
            elif "WAITING" in stdout_text:
                status, reason = "BLOCKED", "waiting"
            else:
                status, reason = "SUCCESS", ""
        if timed_out:
            status, reason = "TIMEOUT", "timeout"
        return WorkerResult(
            worker_id=spec.worker_id,
            returncode=returncode,
            status=status,
            reason=reason,
            stdout_tail=stdout_text[-spec.log_tail_bytes:],
            stderr_tail=stderr_text[-spec.log_tail_bytes:],
            stdout_bytes=original_stdout_bytes,
            stderr_bytes=original_stderr_bytes,
            elapsed_seconds=round(time.monotonic() - started, 3),
            started_at=started_at,
            finished_at=time.time(),
            cleanup_verified=cleanup_verified,
            envelope=envelope,
            log_paths={"stdout": str(stdout_path), "stderr": str(stderr_path)},
            log_truncated=truncated,
        )


def run_node_waves(
    nodes: list[dict],
    *,
    max_concurrency: int = 4,
    run_node=None,
) -> dict[str, dict]:
    """C-T04: topological wave execution of DAG nodes via the SAME core
    (no second Runner). `nodes` carry node_id + dependencies; run_node(node)
    -> {"ok": bool}. Upstream failure marks descendants
    SKIPPED_DEPENDENCY_FAILED (failure propagation, no silent continuation).

    CR-014: independent ready nodes in one wave run CONCURRENTLY (bounded by
    max_concurrency) instead of being serialized node by node.
    """
    if not 1 <= max_concurrency <= 4:
        raise ValueError("max_concurrency must be between 1 and 4")
    remaining = {str(node["node_id"]): dict(node) for node in nodes}
    results: dict[str, dict] = {}
    while remaining:
        ready = [
            node
            for node in remaining.values()
            if all(str(dep) in results for dep in (node.get("dependencies") or []))
        ]
        if not ready:
            raise ValueError(f"unresolvable node set (cycle or missing dep): {sorted(remaining)}")
        failed = {node_id for node_id, item in results.items() if not item.get("ok")}
        skipped: list[dict] = []
        runnable: list[dict] = []
        for node in ready:
            if any(str(dep) in failed for dep in (node.get("dependencies") or [])):
                skipped.append(node)
            else:
                runnable.append(node)
        for node in skipped:
            node_id = str(node["node_id"])
            # Dependency failed in an earlier wave: skip honestly.
            results[node_id] = {"ok": False, "status": "SKIPPED_DEPENDENCY_FAILED"}
            del remaining[node_id]
        if not runnable:
            continue
        if run_node is None:
            for node in runnable:
                node_id = str(node["node_id"])
                results[node_id] = {"ok": True, "status": "READY"}
                del remaining[node_id]
        elif len(runnable) == 1:
            node_id = str(runnable[0]["node_id"])
            outcome = run_node(runnable[0])
            results[node_id] = {"ok": bool(outcome.get("ok", True)), "status": outcome.get("status", "READY")}
            del remaining[node_id]
        else:
            # CR-014: the whole ready wave executes concurrently — the previous
            # sequential loop serialized independent nodes.
            workers = min(max_concurrency, len(runnable))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(run_node, node): node for node in runnable}
                for future in as_completed(futures):
                    node = futures[future]
                    node_id = str(node["node_id"])
                    try:
                        outcome = future.result()
                    except Exception as exc:  # a crashing node must not lose the wave
                        outcome = {"ok": False, "status": "FAILED", "reason": f"wave_execution_error: {exc}"}
                    results[node_id] = {"ok": bool(outcome.get("ok", True)), "status": outcome.get("status", "READY")}
                    del remaining[node_id]
    return results
