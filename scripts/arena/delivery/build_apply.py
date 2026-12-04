"""BB05: Build Apply — plan/preview/approve/apply/verify with recovery evidence.

Approval binds repo (absolute path + git-common-dir), target HEAD, plan hash,
result hash, and an expiry. dirty/HEAD drift/unapproved states refuse. Apply
writes are preflighted (byte preimage of every touched file), ordered
atomically per file, recorded append-only in applied.jsonl; a failure stops
without rollback attempts and emits BUILD_APPLY_FAILED with the applied list.
Winner is kept; no auto stash/reset/push/merge; code Fusion is a separate
authorized user-chosen path (BB06 PoC).
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

APPLY_STEPS = ("plan", "preview", "approve", "apply", "verify")
REASONS = {"dirty", "head_drift", "unapproved", "failed"}


class ApplyError(RuntimeError):
    pass


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _git_common_dir(repo: Path) -> str:
    """Absolute git-common-dir (two distinct non-worktree repos must not both
    bind to the relative literal '.git')."""
    repo = Path(repo).resolve()
    common = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--git-common-dir"],
        capture_output=True, text=True, check=False,
    )
    if common.returncode != 0:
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
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    return {
        "repo": str(repo),
        "git_common_dir": common_dir,
        "target_head": head.stdout.strip(),
    }


def _checks(repo: Path, expected_head: str, expected_plan_hash: str) -> str | None:
    porcelain = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"],
        capture_output=True, text=True, check=False,
    )
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    if porcelain.stdout.strip():
        return "dirty"
    if head.stdout.strip() != expected_head:
        return "head_drift"
    return None


def plan_apply(
    repo: Path, *, files: list[str], patches: dict[str, str], expected_head: str | None = None
) -> dict:
    binding = _repo_binding(repo)
    problem = _checks(repo, expected_head or binding["target_head"], "")
    if problem:
        _emit_rejected(repo, "", problem, run_dir=None)
        raise ApplyError(f"plan refused: {problem}")
    plan_hash = hashlib.sha256(
        json.dumps(
            {
                "repo": binding["repo"],
                "head": binding["target_head"],
                "files": sorted(files),
                "result_hash": hashlib.sha256(
                    json.dumps({k: patches[k] for k in sorted(patches)}, sort_keys=True).encode()
                ).hexdigest(),
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()[:32]
    return {
        "step": "plan",
        "plan_hash": plan_hash,
        "repo": binding["repo"],
        "target_head": binding["target_head"],
        "files": sorted(files),
        "patches": {k: patches[k] for k in sorted(patches)},
    }


def approve_apply(plan: dict, *, reason: str, approval_ttl_hours: float = 24) -> dict:
    expires = _utc_now() + timedelta(hours=approval_ttl_hours)
    return {
        "step": "approve",
        "plan_hash": plan["plan_hash"],
        "repo": plan.get("repo"),
        "git_common_dir": _git_common_dir(plan["repo"]) if plan.get("repo") else None,
        "target_head": plan.get("target_head"),
        "approved": True,
        "reason": reason,
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _validate_approval_binding(repo: Path, plan: dict, approval: dict) -> None:
    """Approval must bind the same repo (absolute + git-common-dir), target
    HEAD, and plan hash as the plan it approves (BB05 bindings). Fail-closed:
    a record that omits any binding field is refused, not skipped."""
    if approval.get("plan_hash") != plan.get("plan_hash"):
        raise ApplyError("approval does not match this plan")
    if not approval.get("approved"):
        raise ApplyError("unapproved: apply requires an approval record")
    missing = [field for field in ("repo", "git_common_dir", "target_head", "expires_at") if not approval.get(field)]
    if missing:
        raise ApplyError(f"approval lacks binding fields: {', '.join(missing)}")
    if str(Path(repo).resolve()) != str(approval["repo"]):
        raise ApplyError("approval binds a different repo")
    if _git_common_dir(repo) != str(approval["git_common_dir"]):
        raise ApplyError("approval binds a different git-common-dir")
    if plan.get("target_head") and approval["target_head"] != plan["target_head"]:
        raise ApplyError("approval binds a different target HEAD")


def apply_plan(repo: Path, plan: dict, approval: dict, *, run_dir: Path) -> dict:
    _validate_approval_binding(repo, plan, approval)
    try:
        expires_at = datetime.strptime(approval["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError) as exc:
        raise ApplyError(f"approval expiry is malformed: {exc}")
    if _utc_now() > expires_at:
        raise ApplyError("approval expired")
    problem = _checks(repo, plan["target_head"], plan["plan_hash"])
    if problem:
        _emit_rejected(repo, plan["plan_hash"], problem, run_dir=run_dir)
        raise ApplyError(f"apply refused: {problem}")
    for relative in plan["files"]:
        if ".." in Path(relative).parts or Path(relative).is_absolute():
            raise ApplyError(f"unsafe path in plan: {relative}")
    repo = Path(repo)
    run_dir = Path(run_dir)
    preimage_dir = run_dir / "apply" / plan["plan_hash"] / "preimage"
    preimage_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Preflight: capture EVERY target file + git status + HEAD before any write.
    preimage_index = preimage_dir / "preimage-index.json"
    preimage_index.write_text(
        json.dumps(
            {
                "git_status": subprocess.run(
                    ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True
                ).stdout,
                "HEAD": plan["target_head"],
                "files": {
                    relative: hashlib.sha256(plan["patches"][relative].encode()).hexdigest()
                    for relative in plan["files"]
                },
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    for relative in plan["files"]:
        source = repo / relative
        target = preimage_dir / relative
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if source.is_file() and not target.exists():
            target.write_bytes(source.read_bytes())
    applied_log = run_dir / "apply" / plan["plan_hash"] / "applied.jsonl"
    applied: list[str] = []
    for relative in plan["files"]:
        source = repo / relative
        if not source.is_file():
            _emit_failed(run_dir, plan["plan_hash"], applied)
            raise ApplyError(f"file vanished mid-apply: {relative}")
        content = plan.get("patches", {}).get(relative)
        if content is None:
            raise ApplyError(f"plan carries no patch content for {relative}")
        tmp = source.with_suffix(source.suffix + ".arena-tmp")
        tmp.write_text(content)
        tmp.chmod(0o644)
        os.replace(tmp, source)
        with applied_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"file": relative, "sha256": hashlib.sha256(content.encode()).hexdigest()}) + "\n")
        applied.append(relative)
    _emit_step(run_dir, "applied", plan["plan_hash"])
    return {"step": "apply", "plan_hash": plan["plan_hash"], "applied": applied}


def verify_apply(repo: Path, plan: dict, *, run_dir: Path | None = None) -> dict:
    """Verify applied files match the plan's recorded hashes (fail-closed)."""
    repo = Path(repo)  # callers (web) pass manifest source_root as str
    binding = _repo_binding(repo)
    run_dir = run_dir or (repo.parent / "runs" / "apply-verify")
    index = {}
    index_path = run_dir / "apply" / plan["plan_hash"] / "preimage" / "preimage-index.json"
    if not index_path.exists():
        raise ApplyError("verify refused: no preimage index (apply never ran or was cleaned)")
    index = json.loads(index_path.read_text())
    mismatches: list[str] = []
    for relative in plan["files"]:
        source = repo / relative
        expected = index["files"].get(relative)
        if expected is None:
            mismatches.append(relative)
            continue
        if not source.is_file() or hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            mismatches.append(relative)
    verified = not mismatches
    _emit_step(run_dir, "verified", plan["plan_hash"] if verified else None, ok=verified)
    return {
        "step": "verify",
        "plan_hash": plan["plan_hash"],
        "repo": binding["repo"],
        "target_head": binding["target_head"],
        "verified": verified,
        "mismatches": mismatches,
    }


def _emit_step(run_dir: Path, step: str, plan_hash: str | None, *, ok: bool = True) -> None:
    if not plan_hash:
        return
    from ..runtime.events import append

    append(
        Path(run_dir) / "events.jsonl",
        f"BUILD_APPLY_{step.upper()}",
        {"step": step, "plan_hash": plan_hash, "ok": ok},
        idempotency_key=f"apply:{Path(run_dir).name}:{step}:{plan_hash}",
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


def _emit_failed(run_dir: Path, plan_hash: str, applied: list[str]) -> None:
    run_dir = Path(run_dir)
    failed = run_dir / "apply" / plan_hash / "BUILD_APPLY_FAILED.json"
    failed.write_text(
        json.dumps({"plan_hash": plan_hash, "applied": applied, "rollback_attempted": False}, indent=2, sort_keys=True) + "\n"
    )
    from ..runtime.events import append

    append(
        run_dir / "events.jsonl",
        "BUILD_APPLY_FAILED",
        {"plan_hash": plan_hash, "applied_count": len(applied), "rollback_attempted": False},
        idempotency_key=f"apply-failed:{run_dir.name}:{plan_hash}",
        stream_id=run_dir.name,
        run_id=run_dir.name,
    )
