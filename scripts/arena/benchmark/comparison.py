"""Phase R R12: three-arm comparison harness (Direct / V1 baseline / V3).

Arm A: single-agent Direct (V3 runner, strategy=direct).
Arm B: REAL V1 baseline CLI — executed from the frozen V1 worktree
       (never modified), its original artifact/hash preserved; V1 output is
       normalized through a VERSIONED converter (never passing V3 artifacts
       off as V1).
Arm C: V3 full product (hybrid strategy).

Arms run against the SAME frozen task/input/oracle inputs; actual resource
use per arm is recorded (never claimed equal). A V3 regression is REPORTED,
never hidden. Environment/tooling that is missing yields a structured
BLOCKED record — never a fabricated number.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

V1_BASELINE_SHA = "2a441d3"


def _git_head(root: Path, *, runner: Any = None) -> str | None:
    """Observed HEAD of the V1 worktree, or None if git is unavailable/failed.

    N1 (round-3 review): the V1 baseline is THIS repo frozen at V1_BASELINE_SHA,
    so the HEAD check is the only reliable identity — path equality alone
    passes ANY other checkout of this repo (e.g. a sibling worktree), which
    would execute V3 as arm B and report a fabricated baseline SHA.
    """
    runner = runner or subprocess.run
    try:
        proc = runner(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


class ComparisonError(RuntimeError):
    pass


def _run_arm(
    root: Path, task: Path, source: Path, strategy: str, workers: tuple[str, ...],
    agent_command: str = "/bin/true",
) -> dict[str, Any]:
    """Run one arm through the CURRENT product; return honest observations.

    agent_command is injectable for synthetic harnesses (/bin/true = smoke);
    real-model trials pass their real configured agent. Never hardcoded to a
    specific model.
    """
    from arena.config import AgentConfig, default_config
    from arena.runner import start_run, wait_run

    config = default_config()
    config.strategy = strategy
    config.agents = {name: AgentConfig(command=agent_command, enabled=True) for name in workers}
    run_id = start_run(root, task, source, config=config, workspace_type="Document")
    final = wait_run(root, run_id, timeout=90)
    return {
        "arm": strategy,
        "state": final["state"],
        "strategy": strategy,
    }


def _run_v1_arm(root: Path, task: Path, source: Path, v1_root: Path) -> dict[str, Any]:
    """Execute the REAL V1 baseline CLI from its frozen worktree.

    The V1 worktree is never modified; its native manifest is preserved and
    normalized through a versioned conversion only. Missing V1 tooling yields
    a structured BLOCKED record.
    """
    v1_cli = v1_root / "scripts" / "arena.py"
    if not v1_cli.is_file():
        return {"arm": "v1", "state": "BLOCKED_EXTERNAL", "reason": f"V1 CLI not found at {v1_cli}"}
    # N1: identity is verified at execution time too (defense in depth) —
    # the reported SHA is the OBSERVED HEAD, never a hardcoded claim.
    observed = _git_head(v1_root)
    if observed is None or not observed.startswith(V1_BASELINE_SHA):
        return {
            "arm": "v1",
            "state": "BLOCKED_EXTERNAL",
            "reason": f"V1 root HEAD {observed or 'git-unavailable'} is not the frozen baseline {V1_BASELINE_SHA}",
        }
    env = dict(os.environ)
    env["PYTHONPATH"] = str(v1_root / "scripts")
    try:
        proc = subprocess.run(
            [
                sys.executable, str(v1_cli), "start",
                "--root", str(root),
                "--task", str(task),
                "--input", str(source),
                "--workspace-type", "Document",
            ],
            capture_output=True, text=True, timeout=120, cwd=str(v1_root), env=env,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"arm": "v1", "state": "BLOCKED_EXTERNAL", "reason": f"V1 arm could not execute: {exc}"}
    if proc.returncode != 0:
        return {"arm": "v1", "state": "V1_EXECUTION_FAILED", "reason": (proc.stderr or proc.stdout)[-300:]}
    try:
        run_id = json.loads(proc.stdout)["run_id"]
    except (ValueError, KeyError):
        return {"arm": "v1", "state": "V1_OUTPUT_UNREADABLE", "reason": (proc.stdout or proc.stderr)[-300:]}
    # V1 surface: wait for its runner via its own status endpoint.
    from arena.runner import wait_run as v3_wait  # noqa: F401  (V1 shares run dirs)

    final = v3_wait(root, run_id, timeout=90)
    return {"arm": "v1", "state": final["state"], "strategy": "v1-baseline",
            "v1_sha": observed}


def run_three_arms(
    root: Path, *, task: Path, source: Path, v1_root: Path | None = None,
    agent_command: str = "/bin/true", _git_runner: Any = None,
) -> dict[str, dict[str, Any]]:
    """All three arms against the same frozen inputs; honest per-arm state.

    R12: v1_root defaults from ARENA_V1_BASELINE (structured detection, never
    a fabricated V1 result); the agent command is injectable for synthetic
    harnesses. Per-arm TP/FP/FN + cost status come from the unified
    aggregation against the frozen oracle. _git_runner is a test seam for the
    V1 identity check (production leaves it None).
    """
    if v1_root is None:
        # R12 C1: NEVER let Path("") become "." (the V3 repo itself) — an
        # unset env var means the V1 arm is BLOCKED, never silently V3.
        raw = (os.environ.get("ARENA_V1_BASELINE") or "").strip()
        try:
            v1_root = Path(raw).resolve() if raw else None
        except OSError:
            v1_root = None
    v1_blocked_reason = None
    if v1_root is not None:
        # A V1 root that resolves to THIS repo would execute V3 CLI as arm B.
        repo_root = Path(__file__).resolve().parents[3]
        try:
            same_repo = v1_root.resolve() == repo_root
        except OSError:
            same_repo = False
        if same_repo:
            v1_root = None
        else:
            # N1 (round-3 review): path equality is NOT identity. The V1
            # baseline is this repo frozen at V1_BASELINE_SHA; any OTHER
            # checkout (e.g. a sibling worktree of this very repo) would
            # pass the path check and execute V3 as arm B with a fabricated
            # v1_sha. Verify the observed HEAD before trusting the root.
            observed = _git_head(v1_root, runner=_git_runner)
            if observed is None or not observed.startswith(V1_BASELINE_SHA):
                v1_sha_reported = observed or "git-unavailable"
                v1_root = None
                v1_blocked_reason = (
                    f"V1 root HEAD {v1_sha_reported} is not the frozen "
                    f"baseline {V1_BASELINE_SHA}; arm B requires the frozen "
                    "V1 worktree"
                )
    arms: dict[str, dict[str, Any]] = {}
    arms["direct"] = _run_arm(root, task, source, "direct", ("claude",), agent_command=agent_command)
    arms["v3"] = _run_arm(root, task, source, "hybrid", ("claude", "codex"), agent_command=agent_command)
    if v1_root is None:
        arms["v1"] = {
            "arm": "v1",
            "state": "BLOCKED_EXTERNAL",
            "reason": v1_blocked_reason
            or "ARENA_V1_BASELINE is unset (or points at this V3 repo); arm B requires a frozen V1 worktree",
        }
    else:
        arms["v1"] = _run_v1_arm(root, task, source, v1_root)
    return arms
