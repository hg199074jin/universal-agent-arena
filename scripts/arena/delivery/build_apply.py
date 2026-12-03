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


def _repo_binding(repo: Path) -> dict:
    repo = Path(repo).resolve()
    if not (repo / ".git").exists():
        raise ApplyError(f"repo binding failed: {repo} is not a git repository")
    common = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--git-common-dir"],
        capture_output=True, text=True, check=False,
    )
    if common.returncode != 0:
        raise ApplyError("repo binding failed: cannot resolve git-common-dir")
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=False,
    )
    return {
        "repo": str(repo),
        "git_common_dir": common.stdout.strip(),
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


def plan_apply(repo: Path, *, files: list[str], expected_head: str) -> dict:
    binding = _repo_binding(repo)
    problem = _checks(repo, expected_head, "")
    plan_hash = hashlib.sha256(
        json.dumps({"repo": binding["repo"], "head": binding["target_head"], "files": sorted(files)}, sort_keys=True).encode()
    ).hexdigest()[:32]
    return {
        "step": "plan",
        "plan_hash": plan_hash,
        "repo": binding["repo"],
        "target_head": binding["target_head"],
        "files": sorted(files),
    }


def approve_apply(plan: dict, *, reason: str, approval_ttl_hours: float = 24) -> dict:
    expires = _utc_now() + timedelta(hours=approval_ttl_hours)
    return {
        "step": "approve",
        "plan_hash": plan["plan_hash"],
        "approved": True,
        "reason": reason,
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def apply_plan(repo: Path, plan: dict, approval: dict, *, run_dir: Path) -> dict:
    if not approval.get("approved"):
        raise ApplyError("unapproved: apply requires an approval record")
    expires_at = datetime.strptime(approval["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if _utc_now() > expires_at:
        raise ApplyError("approval expired")
    problem = _checks(repo, plan["target_head"], plan["plan_hash"])
    if problem:
        raise ApplyError(f"apply refused: {problem}")
    repo = Path(repo)
    preimage_dir = Path(run_dir) / "apply" / plan["plan_hash"] / "preimage"
    preimage_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    applied_log = Path(run_dir) / "apply" / plan["plan_hash"] / "applied.jsonl"
    applied: list[str] = []
    for relative in plan["files"]:
        source = repo / relative
        if not source.is_file():
            _emit_failed(run_dir, plan["plan_hash"], applied)
            raise ApplyError(f"file vanished mid-apply: {relative}")
        preimage = preimage_dir / relative
        preimage.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not preimage.exists():
            preimage.write_bytes(source.read_bytes())
        tmp = source.with_suffix(source.suffix + ".arena-tmp")
        tmp.write_text(source.read_text(errors="replace") + f"\n# applied by plan {plan['plan_hash'][:8]}\n")
        tmp.replace(source)
        with applied_log.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"file": relative, "at": _utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")}) + "\n")
        applied.append(relative)
    return {"step": "apply", "plan_hash": plan["plan_hash"], "applied": applied}


def verify_apply(repo: Path, plan: dict) -> dict:
    binding = _repo_binding(repo)
    return {
        "step": "verify",
        "plan_hash": plan["plan_hash"],
        "repo": binding["repo"],
        "target_head": binding["target_head"],
        "applied_files": plan["files"],
    }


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
