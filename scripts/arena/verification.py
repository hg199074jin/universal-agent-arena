"""Build post-run verification (BA05): isolated, per-candidate, no auto-Apply.

Reuses the frozen candidate snapshot + acceptance argv (one verification
path, not a second runner). All workers must have exited and their process
trees be gone (PID + start token + cleanup_verified) before any candidate
runs. Acceptance fixtures are injected ONLY into the verification copy —
never into worker workspaces or frozen snapshots. Output: BUILD_POSTRUN_VERIFIED
records (private; projected after reveal) carrying isolated_post_run=true,
fixture hash, argv_id, exit_code, stdout hash.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .workspaces import _git, _run_with_group_timeout, build_workspace_env


class PostrunError(RuntimeError):
    pass


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pid_gone(pid: int | None) -> bool:
    if pid is None:
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False  # alive, owned by another user
    except OSError:
        return True
    return False


def cleanup_predicate(worker: dict[str, Any]) -> tuple[bool, str]:
    """Worker is fully cleaned up: verified cleanup AND process tree gone."""
    if not worker.get("cleanup_verified"):
        return False, "cleanup_unverified"
    pid = worker.get("pid")
    if pid is not None and not _pid_gone(int(pid)):
        return False, "worker_process_still_alive"
    return True, "cleaned_up"


def inject_acceptance_fixture(snapshot_dir: Path, fixture_dir: Path | None) -> dict[str, Any]:
    """Copy acceptance fixtures into the verification copy only."""
    if fixture_dir is None:
        return {"injected": False, "fixture_hash": None}
    fixture_dir = Path(fixture_dir)
    if not fixture_dir.is_dir():
        raise PostrunError(f"acceptance fixture dir is not a directory: {fixture_dir}")
    fixture_entries = []
    for path in sorted(fixture_dir.rglob("*")):
        if path.is_file():
            fixture_entries.append((path.relative_to(fixture_dir).as_posix(), _sha256_bytes(path.read_bytes())))
    fixture_hash = _sha256_bytes(json.dumps(fixture_entries, sort_keys=True).encode())
    injected = 0
    for path in sorted(fixture_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(fixture_dir)
        target = snapshot_dir / "acceptance-fixtures" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
        injected += 1
    return {"injected": True, "fixture_hash": fixture_hash, "files": injected}


def verify_candidate_isolated(
    workspace,
    config,
    *,
    acceptance_fixture_dir: Path | None = None,
) -> dict[str, Any]:
    """Freeze (if needed), copy snapshot, inject fixtures, run acceptance."""
    from .workspaces import freeze_workspace, verify_candidate

    frozen = freeze_workspace(workspace)
    if not config.acceptance_argv:
        return {
            "status": "NOT_VERIFIED",
            "passed": False,
            "reason": "acceptance_argv_not_configured",
            "isolated_post_run": True,
            "cleanup": "skipped",
        }
    verification_root = Path(tempfile.mkdtemp(prefix="arena-postrun-"))
    try:
        repo = verification_root / "repo"
        shutil.copytree(frozen.snapshot_dir, repo)
        fixture = inject_acceptance_fixture(repo, Path(acceptance_fixture_dir) if acceptance_fixture_dir else None)
        _git(repo, "init", "-q")
        _git(repo, "config", "user.name", "Arena")
        _git(repo, "config", "user.email", "arena@localhost")
        _git(repo, "add", ".")
        _git(repo, "-c", "user.name=Arena", "-c", "user.email=arena@localhost", "commit", "-qm", "frozen candidate")
        env = build_workspace_env(config, repo)
        try:
            proc = _run_with_group_timeout(
                config.acceptance_argv,
                repo,
                env,
                config.timeouts.verification,
            )
        except subprocess.TimeoutExpired:
            return {
                "status": "TIMEOUT",
                "passed": False,
                "returncode": None,
                "stdout_hash": None,
                "isolated_post_run": True,
                "fixture": fixture,
                "reason": "verification_timeout",
                "cleanup": None,
            }
        stdout_hash = _sha256_bytes(proc.stdout.encode("utf-8", errors="replace"))
        return {
            "status": "PASSED" if proc.returncode == 0 else "FAILED",
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout_hash": stdout_hash,
            "stderr_tail": proc.stderr[-4000:],
            "acceptance_argv": config.acceptance_argv,
            "argv_id": "argv:" + _sha256_bytes(json.dumps(config.acceptance_argv).encode()),
            "isolated_post_run": True,
            "fixture": fixture,
            "tests_modified": None,  # not evaluated in the isolated copy
            "tests_modified_note": "tests diff evaluation requires the worker snapshot diff; recorded there",
            "cleanup": None,
        }
    finally:
        shutil.rmtree(verification_root, ignore_errors=True)


def verify_build_postrun(run, root, config) -> dict[str, Any]:
    """Per-candidate Build verification after all workers are cleaned up."""
    if run.manifest.get("workspace_type") != "Build":
        return {"skipped": True, "reason": "not_a_build_run"}
    cleanup_failures = {
        worker_id: cleanup_predicate(worker)
        for worker_id, worker in (run.manifest.get("workers") or {}).items()
    }
    blocked = {worker_id: reason for worker_id, (ok, reason) in cleanup_failures.items() if not ok}
    if blocked:
        return {"skipped": True, "blocked": blocked, "reason": "workers_not_cleaned_up"}
    results: dict[str, Any] = {}
    for worker_id, worker in (run.manifest.get("workers") or {}).items():
        workspace = _find_workspace(run, worker_id)
        if workspace is None:
            continue
        verification = verify_candidate_isolated(
            workspace,
            config,
            acceptance_fixture_dir=Path(config.acceptance_fixture_dir) if config.acceptance_fixture_dir else None,
        )
        results[worker_id] = verification
        worker["postrun_verification"] = verification
        from .runtime import lifecycle

        lifecycle.append_run_event(
            run,
            "BUILD_POSTRUN_VERIFIED",
            {
                "attempt_ref": worker.get("current_attempt_id") or worker_id,
                "worker_ref": worker_id,
                "isolated_post_run": True,
                "status": verification["status"],
                "passed": verification.get("passed"),
                "fixture_hash": (verification.get("fixture") or {}).get("fixture_hash"),
                "argv_id": verification.get("argv_id"),
                "exit_code": verification.get("returncode"),
                "stdout_hash": verification.get("stdout_hash"),
            },
            key=f"postrun:{worker.get('current_attempt_id') or worker_id}",
            visibility="private",
        )
    run.save_manifest()
    return {"skipped": False, "results": results}


def _find_workspace(run, worker_id: str):
    runtime_path = run.run_dir / "worker-runtime.json"
    if not runtime_path.exists():
        return None
    try:
        runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    for entry in runtime.get("workers", []):
        if entry.get("worker_id") == worker_id:
            from .workspaces import PreparedWorkspace

            archive = Path(entry["archive_dir"])
            return PreparedWorkspace(
                worker_id=worker_id,
                cwd=Path(entry["cwd"]),
                archive_dir=archive,
                workspace_type=entry.get("workspace_type", "Build"),
                task_sha256="",
                source_root=Path(entry.get("source_root", ".")),
                source_snapshot=entry.get("source_snapshot", {}),
                source_head=entry.get("source_head"),
            )
    return None
