"""BB05/RC04: Build Apply — plan/preview/approve/apply/verify.

RC04 closes the release-blocking gaps:

* Plan v2 is canonical: repo realpath + git-common-dir + target HEAD + one
  operation per file (add/modify/delete) with old/new sha256 and mode. The plan
  hash covers the whole content, so editing ``patches``/``files`` without
  re-approval can never reach a write.
* Approve/Apply/Verify recompute the plan hash and every patch byte hash; the
  approval binds plan hash, result hash, operation set, repo, HEAD, approver and
  expiry.
* Paths are checked with a deny-by-default helper (NUL, absolute, drive/UNC,
  ``..``, ``.git`` in any case, symlinked parents, special files, escapes).
* Real text add/modify/delete are supported; binary/symlink/submodule/special
  files BLOCK at plan time with the real observed state (never an empty plan).
* Apply captures the true OLD preimage, then revalidates HEAD and each target
  immediately before writing under a per-repo lock, using a unique temp file in
  the target directory (never a fixed ``.arena-tmp``).
* Verify re-derives everything from actual files/modes/HEAD, and optionally runs
  the frozen acceptance command.

No automatic rollback: a mid-write failure records exactly what was applied and
what was not, for an operator-directed recovery.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

APPLY_STEPS = ("plan", "preview", "approve", "apply", "verify")
REASONS = {"dirty", "head_drift", "unapproved", "failed", "git_error", "blocked"}
PLAN_SCHEMA_VERSION = 2
_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class ApplyError(RuntimeError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _canonical(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        # No git on PATH: fail as a refused apply, never as a traceback
        # escaping the CLI.
        raise ApplyError(f"BLOCKED: git is not available: {exc}") from exc


def _git_common_dir(repo: Path) -> str:
    """Absolute git-common-dir (two distinct repos must not both bind '.')."""
    repo = Path(repo).resolve()
    common = _git(repo, "rev-parse", "--git-common-dir")
    if common.returncode != 0 or not common.stdout.strip():
        raise ApplyError("repo binding failed: cannot resolve git-common-dir")
    path = Path(common.stdout.strip())
    if not path.is_absolute():
        path = repo / path
    return str(path.resolve())


def _repo_binding(repo: Path) -> dict:
    repo = Path(repo).resolve()
    if not (repo / ".git").exists():
        raise ApplyError(f"repo binding failed: {repo} is not a git repository")
    common_dir = _git_common_dir(repo)
    head = _git(repo, "rev-parse", "HEAD")
    if head.returncode != 0 or not head.stdout.strip():
        raise ApplyError("repo binding failed: cannot resolve HEAD")
    value = head.stdout.strip()
    if not re.fullmatch(r"[0-9a-f]{40,64}", value):
        raise ApplyError("repo binding failed: HEAD is not a commit id")
    return {
        "repo": str(repo),
        "repo_realpath": str(repo),
        "git_common_dir": common_dir,
        "target_head": value,
    }


def _checks(repo: Path, expected_head: str) -> str | None:
    """Clean worktree + exact HEAD, using return codes (never empty stdout)."""
    porcelain = _git(repo, "status", "--porcelain")
    if porcelain.returncode != 0:
        return "git_error"
    head = _git(repo, "rev-parse", "HEAD")
    if head.returncode != 0:
        return "git_error"
    if porcelain.stdout.strip():
        return "dirty"
    if head.stdout.strip() != expected_head:
        return "head_drift"
    return None


def _validate_segment_path(relative: Any) -> str:
    """Deny-by-default relative path validation (cross-platform)."""
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise ApplyError("BLOCKED: empty, non-string, or NUL-containing path")
    if "\\" in relative:
        raise ApplyError(f"BLOCKED: backslash path is not portable: {relative!r}")
    if relative.startswith("/") or relative.startswith("//"):
        raise ApplyError(f"BLOCKED: absolute/UNC path: {relative!r}")
    if re.match(r"^[A-Za-z]:", relative):
        raise ApplyError(f"BLOCKED: drive-qualified path: {relative!r}")
    pure = PurePosixPath(relative)
    if pure.is_absolute():
        raise ApplyError(f"BLOCKED: absolute path: {relative!r}")
    if pure.as_posix() != relative:
        raise ApplyError(f"BLOCKED: non-canonical path alias: {relative!r}")
    for part in pure.parts:
        if part in {"", ".", ".."}:
            raise ApplyError(f"BLOCKED: path traversal/alias component in {relative!r}")
        if part.lower() == ".git":
            raise ApplyError(f"BLOCKED: .git path component in {relative!r}")
        if part.endswith(" ") or part.endswith("."):
            raise ApplyError(f"BLOCKED: trailing dot/space path component in {relative!r}")
        if part.split(".")[0].upper() in _WINDOWS_RESERVED:
            raise ApplyError(f"BLOCKED: reserved device name in {relative!r}")
    return pure.as_posix()


def safe_target_path(repo: Path, relative: str, *, must_exist: bool | None = None) -> Path:
    """Resolve one plan path; reject symlinks/special files and escapes."""
    canonical = _validate_segment_path(relative)
    repo_real = Path(repo).resolve()
    parts = PurePosixPath(canonical).parts
    current = repo_real
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ApplyError(f"BLOCKED: symlinked parent in path {relative!r}")
        if current.exists() and not current.is_dir():
            raise ApplyError(f"BLOCKED: non-directory parent in path {relative!r}")
    target = repo_real.joinpath(*parts)
    if target.is_symlink():
        raise ApplyError(f"BLOCKED: target is a symlink: {relative!r}")
    exists = target.exists()
    if must_exist is True and not exists:
        raise ApplyError(f"BLOCKED: target does not exist: {relative!r}")
    if must_exist is False and exists:
        raise ApplyError(f"BLOCKED: target already exists (add conflict): {relative!r}")
    if exists and not stat.S_ISREG(target.lstat().st_mode):
        raise ApplyError(f"BLOCKED: target is not a regular file: {relative!r}")
    resolved = Path(os.path.realpath(target))
    if resolved != repo_real and repo_real not in resolved.parents:
        raise ApplyError(f"BLOCKED: path escapes the repository: {relative!r}")
    return target


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_text(text: str) -> str:
    return _sha256_bytes(text.encode("utf-8"))


def _read_text_file(path: Path, relative: str) -> bytes:
    data = path.read_bytes()
    if b"\x00" in data:
        raise ApplyError(
            f"BLOCKED: binary file (NUL byte) is not supported by text apply: {relative}"
        )
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        raise ApplyError(f"BLOCKED: non-UTF-8 file is not supported by text apply: {relative}")
    return data


def _file_mode(path: Path) -> int:
    mode = stat.S_IMODE(path.lstat().st_mode)
    if mode & ~0o777:
        raise ApplyError(f"BLOCKED: special permission bits on {path}")
    return mode


def _mode_matches(path: Path, expected: int) -> bool:
    """True when the on-disk mode honours the plan.

    Windows has no POSIX mode bits: os.chmod only toggles the read-only
    attribute, so every writable file reports 0o666 whatever 0o644/0o600 the
    plan recorded. Compare the single bit the OS actually enforces there.
    """
    actual = _file_mode(path)
    if actual == expected:
        return True
    if os.name == "nt":
        return bool(actual & 0o200) == bool(expected & 0o200)
    return False


def _conflict_free(paths: list[str]) -> None:
    seen: dict[str, str] = {}
    for path in paths:
        key = path.casefold()
        if key in seen:
            raise ApplyError(f"BLOCKED: duplicate/alias path in plan: {path!r} vs {seen[key]!r}")
        seen[key] = path
    ordered = sorted(seen)
    for index, path in enumerate(ordered):
        for other in ordered[index + 1:]:
            if other.startswith(path + "/"):
                raise ApplyError(f"BLOCKED: file/directory conflict: {path!r} vs {other!r}")


def _operation_for(
    repo: Path, relative: str, new_text: str, *, new_mode: int | None, delete: bool
) -> dict:
    target = safe_target_path(repo, relative, must_exist=(True if delete else None))
    exists = target.exists()
    old_sha = None
    old_mode = None
    if exists:
        old_bytes = _read_text_file(target, relative)
        old_sha = _sha256_bytes(old_bytes)
        old_mode = _file_mode(target)
    if delete:
        if not exists:
            raise ApplyError(f"BLOCKED: cannot delete missing file: {relative!r}")
        return {
            "op": "delete",
            "path": relative,
            "old_sha256": old_sha,
            "old_mode": old_mode,
            "new_sha256": None,
            "new_mode": None,
            "artifact_ref": None,
        }
    if "\x00" in new_text:
        raise ApplyError(f"BLOCKED: new content contains NUL (binary): {relative!r}")
    try:
        encoded = new_text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ApplyError(f"BLOCKED: new content is not UTF-8: {relative!r}: {exc}")
    if new_mode is None:
        new_mode = old_mode if exists else 0o644
    if not isinstance(new_mode, int) or isinstance(new_mode, bool) or new_mode & ~0o777:
        raise ApplyError(f"BLOCKED: invalid new mode for {relative!r}")
    return {
        "op": "modify" if exists else "add",
        "path": relative,
        "old_sha256": old_sha,
        "old_mode": old_mode,
        "new_sha256": _sha256_bytes(encoded),
        "new_mode": new_mode,
        "artifact_ref": f"sha256:{_sha256_bytes(encoded)}",
    }


def _plan_body(plan: dict) -> dict:
    keys = (
        "schema_version",
        "run_id",
        "repo_realpath",
        "git_common_dir",
        "target_head",
        "source_base_head",
        "source",
        "binding",
        "operations",
        "files",
        "deletions",
        "patches",
        "result_hash",
        "no_changes",
    )
    return {key: plan.get(key) for key in keys}


def compute_plan_hash(plan: dict) -> str:
    return _sha256_text(_canonical(_plan_body(plan)))


def _result_hash(operations: list[dict], patches: dict[str, str], deletions: list[str]) -> str:
    return _sha256_text(
        _canonical(
            {
                "operations": [
                    {
                        "op": operation["op"],
                        "path": operation["path"],
                        "new_sha256": operation["new_sha256"],
                        "new_mode": operation["new_mode"],
                    }
                    for operation in sorted(operations, key=lambda item: item["path"])
                ],
                "patches": {path: patches[path] for path in sorted(patches)},
                "deletions": sorted(deletions),
            }
        )
    )


def plan_apply(
    repo: Path,
    *,
    files: list[str],
    patches: dict[str, str],
    expected_head: str | None = None,
    deletions: list[str] | None = None,
    modes: dict[str, int] | None = None,
    run_id: str | None = None,
    source: str = "operator",
    binding: dict | None = None,
    allow_empty: bool = False,
) -> dict:
    binding_info = _repo_binding(repo)
    if expected_head is not None:
        if not isinstance(expected_head, str) or not re.fullmatch(r"[0-9a-f]{40,64}", expected_head):
            raise ApplyError("plan refused: expected_head must be a full commit id")
    problem = _checks(repo, expected_head or binding_info["target_head"])
    if problem:
        _emit_rejected(repo, "", problem, run_dir=None)
        raise ApplyError(f"plan refused: {problem}")

    files = [str(path) for path in files]
    deletions = [str(path) for path in (deletions or [])]
    patches = {str(path): patches[path] for path in patches}
    modes = {str(path): modes[path] for path in (modes or {})}
    for path in files:
        _validate_segment_path(path)
        if path not in patches:
            raise ApplyError(f"plan refused: no patch content for {path!r}")
    for path in deletions:
        _validate_segment_path(path)
        if path in patches or path in files:
            raise ApplyError(f"plan refused: {path!r} is both modified and deleted")
    _conflict_free(files + deletions)
    if not files and not deletions:
        if not allow_empty:
            raise ApplyError(
                "BLOCKED: empty plan — an apply must name real add/modify/delete operations"
            )
        operations: list[dict] = []
    else:
        operations = []
        for path in sorted(files):
            operations.append(
                _operation_for(repo, path, patches[path], new_mode=modes.get(path), delete=False)
            )
        for path in sorted(deletions):
            operations.append(
                _operation_for(repo, path, "", new_mode=None, delete=True)
            )
        operations.sort(key=lambda item: item["path"])
    body = {
        "schema_version": PLAN_SCHEMA_VERSION,
        "run_id": run_id,
        "repo": str(Path(repo).resolve()),
        "repo_realpath": binding_info["repo_realpath"],
        "git_common_dir": binding_info["git_common_dir"],
        "target_head": binding_info["target_head"],
        "source_base_head": expected_head or binding_info["target_head"],
        "source": source,
        "binding": binding or {},
        "operations": operations,
        "files": sorted(files),
        "deletions": sorted(deletions),
        "patches": {path: patches[path] for path in sorted(patches)},
        "no_changes": not files and not deletions,
        "result_hash": _result_hash(operations, patches, deletions),
    }
    body["plan_hash"] = compute_plan_hash(body)
    body["step"] = "plan"
    return body


def _require_valid_plan(plan: dict) -> None:
    stored = plan.get("plan_hash")
    actual = compute_plan_hash(plan)
    if not isinstance(stored, str) or stored != actual:
        raise ApplyError(
            "plan refused: plan_hash does not match the plan content (tampered or stale plan)"
        )
    operations = plan.get("operations")
    if not isinstance(operations, list):
        raise ApplyError("plan refused: missing operations")
    if plan.get("result_hash") != _result_hash(
        operations, plan.get("patches") or {}, plan.get("deletions") or []
    ):
        raise ApplyError("plan refused: result hash does not match operations/patches")


def approve_apply(
    plan: dict,
    *,
    reason: str,
    approval_ttl_hours: float = 24,
    approver: str = "operator",
    source: str = "cli",
) -> dict:
    _require_valid_plan(plan)
    if not plan.get("operations") and not plan.get("no_changes"):
        raise ApplyError("approval refused: the plan has no operations")
    expires = _utc_now() + timedelta(hours=approval_ttl_hours)
    operation_set = _sha256_text(
        _canonical(
            [
                {
                    "op": operation.get("op"),
                    "path": operation.get("path"),
                    "old_sha256": operation.get("old_sha256"),
                    "new_sha256": operation.get("new_sha256"),
                }
                for operation in sorted(plan.get("operations") or [], key=lambda item: item.get("path", ""))
            ]
        )
    )
    return {
        "step": "approve",
        "plan_hash": plan["plan_hash"],
        "result_hash": plan.get("result_hash"),
        "operation_set_sha256": operation_set,
        "repo": plan.get("repo_realpath"),
        "repo_realpath": plan.get("repo_realpath"),
        "git_common_dir": plan.get("git_common_dir"),
        "target_head": plan.get("target_head"),
        "approver": approver,
        "source": source,
        "approved": True,
        "reason": reason,
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _validate_approval_binding(repo: Path, plan: dict, approval: dict) -> None:
    """Fail closed on any missing or divergent approval binding."""
    _require_valid_plan(plan)
    if approval.get("plan_hash") != plan.get("plan_hash"):
        raise ApplyError("approval does not match this plan")
    if not approval.get("approved"):
        raise ApplyError("unapproved: apply requires an approval record")
    missing = [
        field
        for field in (
            "repo",
            "git_common_dir",
            "target_head",
            "expires_at",
            "result_hash",
            "operation_set_sha256",
            "approver",
        )
        if not approval.get(field)
    ]
    if missing:
        raise ApplyError(f"approval lacks binding fields: {', '.join(missing)}")
    repo_real = str(Path(repo).resolve())
    if repo_real != str(approval["repo"]) or repo_real != str(plan.get("repo_realpath")):
        raise ApplyError("approval binds a different repo")
    if plan.get("repo_realpath") not in {None, repo_real}:
        raise ApplyError("plan binds a different repo")
    if _git_common_dir(repo) != str(approval["git_common_dir"]):
        raise ApplyError("approval binds a different git-common-dir")
    if approval["target_head"] != plan.get("target_head"):
        raise ApplyError("approval binds a different target HEAD")
    if approval.get("result_hash") != plan.get("result_hash"):
        raise ApplyError("approval binds a different result hash")


def _capture_preimage(
    repo: Path, plan: dict, preimage_dir: Path
) -> dict[str, dict]:
    """Capture actual old bytes/hash/mode for every operation (preflight)."""
    index: dict[str, dict] = {}
    preimage_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    for operation in plan["operations"]:
        relative = operation["path"]
        delete = operation["op"] == "delete"
        target = safe_target_path(
            repo, relative, must_exist=True if delete else (False if operation["op"] == "add" else None)
        )
        exists = target.exists()
        if operation["op"] == "add":
            if exists:
                raise ApplyError(f"BLOCKED: add target appeared before apply: {relative}")
            index[relative] = {
                "op": "add",
                "existed": False,
                "old_sha256": None,
                "old_mode": None,
                "path": None,
            }
            continue
        if not exists:
            raise ApplyError(f"preflight failed: target vanished: {relative}")
        data = _read_text_file(target, relative)
        old_sha = _sha256_bytes(data)
        old_mode = _file_mode(target)
        if old_sha != operation["old_sha256"]:
            raise ApplyError(f"preflight failed: preimage changed for {relative}")
        if old_mode != operation["old_mode"]:
            raise ApplyError(f"preflight failed: mode changed for {relative}")
        stored = preimage_dir / relative
        stored.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        stored.write_bytes(data)
        stored.chmod(0o600)
        index[relative] = {
            "op": operation["op"],
            "existed": True,
            "old_sha256": old_sha,
            "old_mode": old_mode,
            "path": str(stored.relative_to(preimage_dir.parent.parent)),
        }
    return index


def _preimage_index_path(run_dir: Path, plan_hash: str) -> Path:
    return Path(run_dir) / "apply" / plan_hash / "preimage" / "preimage-index.json"


def apply_plan(
    repo: Path,
    plan: dict,
    approval: dict,
    *,
    run_dir: Path,
    acceptance_argv: list[str] | None = None,
) -> dict:
    _validate_approval_binding(repo, plan, approval)
    try:
        expires_at = datetime.strptime(
            approval["expires_at"], "%Y-%m-%dT%H:%M:%SZ"
        ).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError) as exc:
        raise ApplyError(f"approval expiry is malformed: {exc}")
    if _utc_now() > expires_at:
        raise ApplyError("approval expired")
    if plan.get("no_changes") or not plan.get("operations"):
        raise ApplyError("apply refused: the approved plan contains no operations")
    problem = _checks(repo, plan["target_head"])
    if problem:
        _emit_rejected(repo, plan.get("plan_hash", ""), problem, run_dir=run_dir)
        raise ApplyError(f"apply refused: {problem}")
    repo = Path(repo).resolve()
    run_dir = Path(run_dir)
    plan_hash = plan["plan_hash"]
    preimage_dir = run_dir / "apply" / plan_hash / "preimage"
    index = _capture_preimage(repo, plan, preimage_dir)
    index_payload = {
        "plan_hash": plan_hash,
        "git_status": _git(repo, "status", "--porcelain").stdout,
        "HEAD": plan["target_head"],
        "operations": index,
    }
    index_path = preimage_dir / "preimage-index.json"
    tmp_index = index_path.with_name(index_path.name + f".{os.getpid()}.tmp")
    tmp_index.write_text(json.dumps(index_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    tmp_index.chmod(0o600)
    os.replace(tmp_index, index_path)

    applied_log = run_dir / "apply" / plan_hash / "applied.jsonl"
    applied: list[dict] = []
    from ..runtime.locks import StreamWriteLock

    lock_target = Path(plan["git_common_dir"]) / "arena-apply"
    try:
        with StreamWriteLock(lock_target):
            # Re-check the frozen repository identity immediately before writes.
            current = _repo_binding(repo)
            if current["git_common_dir"] != plan["git_common_dir"]:
                raise ApplyError("apply refused: git-common-dir changed")
            head = _git(repo, "rev-parse", "HEAD")
            if head.returncode != 0 or head.stdout.strip() != plan["target_head"]:
                raise ApplyError("apply refused: head_drift")
            for operation in plan["operations"]:
                relative = operation["path"]
                target = safe_target_path(
                    repo,
                    relative,
                    must_exist=True if operation["op"] == "delete"
                    else (False if operation["op"] == "add" else None),
                )
                record = index[relative]
                if operation["op"] == "add":
                    if target.exists():
                        raise ApplyError(f"apply refused: add target appeared: {relative}")
                else:
                    if not target.exists() or target.is_symlink():
                        raise ApplyError(f"apply refused: target vanished/changed: {relative}")
                    if _sha256_bytes(target.read_bytes()) != record["old_sha256"]:
                        raise ApplyError(f"apply refused: preimage changed: {relative}")
                    if not _mode_matches(target, record["old_mode"]):
                        raise ApplyError(f"apply refused: mode changed: {relative}")
                try:
                    if operation["op"] == "delete":
                        os.unlink(target)
                    else:
                        content = plan["patches"][relative].encode("utf-8")
                        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        fd, tmp_name = tempfile.mkstemp(
                            prefix=f".{target.name}.arena-", dir=str(target.parent)
                        )
                        try:
                            with os.fdopen(fd, "wb") as handle:
                                handle.write(content)
                                handle.flush()
                                os.fsync(handle.fileno())
                            os.chmod(tmp_name, int(operation["new_mode"]))
                            os.replace(tmp_name, target)
                        except BaseException:
                            try:
                                os.unlink(tmp_name)
                            except OSError:
                                pass
                            raise
                except Exception as exc:
                    _emit_failed(
                        run_dir,
                        plan_hash,
                        [item["file"] for item in applied],
                        failed_path=relative,
                        reason=str(exc)[:300],
                        not_applied=[
                            item["path"]
                            for item in plan["operations"][len(applied):]
                        ],
                    )
                    raise ApplyError(f"apply failed at {relative}: {exc}") from exc
                entry = {
                    "op": operation["op"],
                    "file": relative,
                    "old_sha256": operation["old_sha256"],
                    "new_sha256": operation["new_sha256"],
                    "new_mode": operation["new_mode"],
                }
                with applied_log.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry, sort_keys=True) + "\n")
                applied.append(entry)
    finally:
        pass
    _emit_step(run_dir, "applied", plan_hash)
    acceptance = None
    if acceptance_argv:
        acceptance = _run_acceptance(repo, acceptance_argv)
    return {
        "step": "apply",
        "plan_hash": plan_hash,
        "applied": [item["file"] for item in applied],
        "deleted": [item["file"] for item in applied if item["op"] == "delete"],
        "acceptance": acceptance,
    }


def _run_acceptance(repo: Path, argv: list[str], *, timeout: float = 300.0) -> dict:
    if not argv or not all(isinstance(item, str) and item for item in argv):
        raise ApplyError("acceptance command is invalid")
    try:
        proc = subprocess.run(
            argv,
            cwd=str(repo),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT", "passed": False}
    return {
        "status": "PASSED" if proc.returncode == 0 else "FAILED",
        "passed": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout_tail": proc.stdout[-4000:],
        "stderr_tail": proc.stderr[-4000:],
    }


def verify_apply(
    repo: Path,
    plan: dict,
    *,
    run_dir: Path | None = None,
    acceptance_argv: list[str] | None = None,
) -> dict:
    """Verify actual files/modes/HEAD (and optionally acceptance) — fail-closed."""
    _require_valid_plan(plan)
    repo = Path(repo).resolve()
    binding = _repo_binding(repo)
    run_dir = run_dir or (repo.parent / "runs" / "apply-verify")
    index_path = _preimage_index_path(run_dir, plan["plan_hash"])
    if not index_path.exists():
        raise ApplyError("verify refused: no preimage index (apply never ran or was cleaned)")
    index = json.loads(index_path.read_text(encoding="utf-8"))
    if index.get("plan_hash") != plan["plan_hash"]:
        raise ApplyError("verify refused: preimage index belongs to another plan")
    if binding["git_common_dir"] != plan["git_common_dir"]:
        raise ApplyError("verify refused: git-common-dir changed")
    head = _git(repo, "rev-parse", "HEAD")
    mismatches: list[str] = []
    if head.returncode != 0 or head.stdout.strip() != plan["target_head"]:
        mismatches.append("HEAD")
    for operation in plan["operations"]:
        relative = operation["path"]
        try:
            target = safe_target_path(
                repo,
                relative,
                must_exist=True if operation["op"] != "delete"
                else (False if operation["op"] == "delete" else None),
            )
        except ApplyError:
            mismatches.append(relative)
            continue
        if operation["op"] == "delete":
            if target.exists():
                mismatches.append(relative)
            continue
        if not target.is_file() or target.is_symlink():
            mismatches.append(relative)
            continue
        if _sha256_bytes(target.read_bytes()) != operation["new_sha256"]:
            mismatches.append(relative)
            continue
        if not _mode_matches(target, operation["new_mode"]):
            mismatches.append(relative)
    acceptance = None
    if acceptance_argv:
        acceptance = _run_acceptance(repo, acceptance_argv)
    verified = not mismatches and (acceptance is None or acceptance.get("passed") is True)
    _emit_step(run_dir, "verified", plan["plan_hash"] if verified else None, ok=verified)
    return {
        "step": "verify",
        "plan_hash": plan["plan_hash"],
        "repo": binding["repo"],
        "target_head": binding["target_head"],
        "verified": verified,
        "mismatches": mismatches,
        "acceptance": acceptance,
    }


def _emit_step(run_dir: Path, step: str, plan_hash: str | None, *, ok: bool = True) -> None:
    if not plan_hash:
        return
    from ..runtime.events import append

    append(
        Path(run_dir) / "events.jsonl",
        f"BUILD_APPLY_{step.upper()}",
        {"step": step, "plan_hash": plan_hash, "ok": ok},
        idempotency_key=f"apply:{Path(run_dir).name}:{step}:{plan_hash}:{ok}",
        stream_id=Path(run_dir).name,
        run_id=Path(run_dir).name,
    )


def _emit_rejected(repo: Path, plan_hash: str, reason: str, *, run_dir: Path | None) -> None:
    if run_dir is None:
        return
    from ..runtime.events import append

    append(
        Path(run_dir) / "events.jsonl",
        "APPLY_REJECTED",
        {"reason": reason, "plan_hash": plan_hash},
        idempotency_key=f"apply-rejected:{Path(run_dir).name}:{plan_hash}:{reason}",
        stream_id=Path(run_dir).name,
        run_id=Path(run_dir).name,
    )


def _emit_failed(
    run_dir: Path,
    plan_hash: str,
    applied: list[str],
    *,
    failed_path: str | None = None,
    reason: str | None = None,
    not_applied: list[str] | None = None,
) -> None:
    run_dir = Path(run_dir)
    failed = run_dir / "apply" / plan_hash / "BUILD_APPLY_FAILED.json"
    failed.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    failed.write_text(
        json.dumps(
            {
                "plan_hash": plan_hash,
                "applied": applied,
                "failed_path": failed_path,
                "reason": reason,
                "not_applied": not_applied or [],
                "rollback_attempted": False,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n", encoding="utf-8", newline="\n"
    )
    from ..runtime.events import append

    append(
        run_dir / "events.jsonl",
        "BUILD_APPLY_FAILED",
        {
            "plan_hash": plan_hash,
            "applied_count": len(applied),
            "failed_path": failed_path,
            "not_applied": not_applied or [],
            "rollback_attempted": False,
        },
        idempotency_key=f"apply-failed:{run_dir.name}:{plan_hash}:{failed_path}",
        stream_id=run_dir.name,
        run_id=run_dir.name,
    )
