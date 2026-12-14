from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


def _bind_win32_kernel32():
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.windll.kernel32
    if not getattr(k32, "_arena_bound", False):
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.GetProcessTimes.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
            ctypes.POINTER(wintypes.FILETIME),
        ]
        k32.GetProcessTimes.restype = wintypes.BOOL
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.TerminateProcess.restype = wintypes.BOOL
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32._arena_bound = True
    return k32


def _windows_open_query_handle(pid: int):
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    k32 = _bind_win32_kernel32()
    handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    return handle or None


def _windows_close_handle(handle) -> None:
    if handle:
        _bind_win32_kernel32().CloseHandle(handle)


def _windows_process_exists(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    STILL_ACTIVE = 259
    handle = _windows_open_query_handle(pid)
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if not _bind_win32_kernel32().GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return False
        return exit_code.value == STILL_ACTIVE
    finally:
        _windows_close_handle(handle)


def _windows_pid_creation_ns100(pid: int) -> int | None:
    """Return 64-bit Win32 FILETIME creation stamp (100ns ticks) or None if unavailable."""
    import ctypes
    from ctypes import wintypes

    handle = _windows_open_query_handle(pid)
    if not handle:
        return None
    try:
        creation = wintypes.FILETIME()
        exit_time = wintypes.FILETIME()
        kernel_time = wintypes.FILETIME()
        user_time = wintypes.FILETIME()
        if not _bind_win32_kernel32().GetProcessTimes(
            handle,
            ctypes.byref(creation),
            ctypes.byref(exit_time),
            ctypes.byref(kernel_time),
            ctypes.byref(user_time),
        ):
            return None
        return (int(creation.dwHighDateTime) << 32) | int(creation.dwLowDateTime)
    finally:
        _windows_close_handle(handle)


def _windows_pid_start_token(pid: int) -> str:
    val = _windows_pid_creation_ns100(pid)
    return f"{val:016x}" if val is not None else ""


def _windows_descendant_pids(root_pid: int) -> list[int]:
    """Enumerate child processes bottom-up via Win32 Toolhelp32 with FILETIME PID-reuse guard."""
    import ctypes
    from ctypes import wintypes

    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
    k32 = _bind_win32_kernel32()
    root_ctime = _windows_pid_creation_ns100(root_pid)

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        ]

    k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32FirstW.restype = wintypes.BOOL
    k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    k32.Process32NextW.restype = wintypes.BOOL

    snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID_HANDLE_VALUE or not snap:
        return []
    children_map: dict[int, list[int]] = {}
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = k32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children_map.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = k32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        _windows_close_handle(snap)

    ordered: list[int] = []
    visited: set[int] = set()

    def _visit(pid_val: int, parent_ctime: int | None) -> None:
        if pid_val in visited or pid_val <= 0:
            return
        cur_ctime = parent_ctime if pid_val == root_pid else _windows_pid_creation_ns100(pid_val)
        # PID-reuse guard: a descendant cannot have an older creation FILETIME than its ancestor
        if pid_val != root_pid and parent_ctime is not None and cur_ctime is not None and cur_ctime < parent_ctime:
            return
        visited.add(pid_val)
        for child in children_map.get(pid_val, []):
            _visit(child, cur_ctime or parent_ctime)
        ordered.append(pid_val)

    _visit(root_pid, root_ctime)
    return ordered


def _windows_terminate_tree(pid: int) -> bool:
    import ctypes

    if not _windows_process_exists(pid):
        return True
    PROCESS_TERMINATE = 0x0001
    PROCESS_SYNCHRONIZE = 0x00100000
    k32 = _bind_win32_kernel32()
    root_start = _windows_pid_start_token(pid)
    try:
        targets = _windows_descendant_pids(pid) or [pid]
        target_tokens = {t: _windows_pid_start_token(t) for t in targets}
        for target_pid in targets:
            expected_tok = target_tokens.get(target_pid, "")
            # Re-verify PID wasn't recycled before OpenProcess
            if expected_tok and _windows_pid_start_token(target_pid) != expected_tok:
                continue
            handle = k32.OpenProcess(PROCESS_TERMINATE | PROCESS_SYNCHRONIZE, False, int(target_pid))
            if not handle:
                continue
            try:
                term_ok = k32.TerminateProcess(handle, 1)
                if term_ok:
                    k32.WaitForSingleObject(handle, 1000)
                elif _windows_process_exists(target_pid):
                    return False
            finally:
                _windows_close_handle(handle)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            alive = False
            for t in targets:
                if _windows_process_exists(t):
                    tok_now = _windows_pid_start_token(t)
                    tok_exp = target_tokens.get(t, "")
                    if not tok_exp or tok_now == tok_exp:
                        alive = True
                        break
            if not alive:
                return True
            time.sleep(0.05)
        for t in targets:
            if _windows_process_exists(t):
                tok_now = _windows_pid_start_token(t)
                tok_exp = target_tokens.get(t, "")
                if not tok_exp or tok_now == tok_exp:
                    return False
        if root_start and _windows_pid_start_token(pid) == root_start and _windows_process_exists(pid):
            return False
        return True
    except Exception:
        # Last-resort fallback to taskkill only if Win32 API snapshot fails
        proc = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode == 0:
            return True
        return not _windows_process_exists(pid)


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
