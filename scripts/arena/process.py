from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


def _windows_open_query_handle(pid: int):
    import ctypes

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    return handle or None


def _windows_close_handle(handle) -> None:
    import ctypes

    ctypes.windll.kernel32.CloseHandle(handle)


def _windows_process_exists(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    STILL_ACTIVE = 259
    handle = _windows_open_query_handle(pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if not ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == STILL_ACTIVE
    finally:
        _windows_close_handle(handle)


def _windows_pid_start_token(pid: int) -> str:
    import ctypes
    from ctypes import wintypes

    handle = _windows_open_query_handle(pid)
    if not handle:
        return ""
    try:
        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not ctypes.windll.kernel32.GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            return ""
        return f"{creation.dwHighDateTime:08x}{creation.dwLowDateTime:08x}"
    finally:
        _windows_close_handle(handle)


def _windows_terminate_tree(pid: int) -> bool:
    # Windows has no POSIX process groups; taskkill /T terminates the whole tree.
    proc = subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode == 0:
        return True
    return not _windows_process_exists(pid)  # already gone counts as terminated


def pid_start_token(pid: int) -> str:
    if os.name == "nt":
        return _windows_pid_start_token(pid)
    try:
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart="],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def process_group_exists(pgid: int) -> bool:
    if os.name == "nt":
        return _windows_process_exists(pgid)
    try:
        os.killpg(pgid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def terminate_process_group(pgid: int, grace_seconds: float = 5.0, reap=None) -> bool:
    if os.name == "nt":
        if not _windows_process_exists(pgid):
            return True
        if not _windows_terminate_tree(pgid):
            return False
        deadline = time.monotonic() + grace_seconds
        while time.monotonic() < deadline:
            if reap is not None:
                try:
                    reap()
                except Exception:
                    pass
            if not _windows_process_exists(pgid):
                return True
            time.sleep(0.1)
        return not _windows_process_exists(pgid)
    if not process_group_exists(pgid):
        return True
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        if reap is not None:
            try:
                reap()
            except Exception:
                pass
        if not process_group_exists(pgid):
            return True
        time.sleep(0.1)
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    for _ in range(20):
        if not process_group_exists(pgid):
            return True
        time.sleep(0.1)
    return False


def cancel_process(pid: int, expected_start_token: str) -> bool:
    current = pid_start_token(pid)
    if not current or current != expected_start_token:
        return False
    return terminate_process_group(pid)
