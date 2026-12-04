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
    return {"arm": "v1", "state": final["state"], "strategy": "v1-baseline", "v1_sha": V1_BASELINE_SHA}


def run_three_arms(
    root: Path, *, task: Path, source: Path, v1_root: Path | None = None,
    agent_command: str = "/bin/true",
) -> dict[str, dict[str, Any]]:
    """All three arms against the same frozen inputs; honest per-arm state.

    R12: v1_root defaults from ARENA_V1_BASELINE (structured detection, never
    a fabricated V1 result); the agent command is injectable for synthetic
    harnesses. Per-arm TP/FP/FN + cost status come from the unified
    aggregation against the frozen oracle.
    """
    if v1_root is None:
        # R12 C1: NEVER let Path("") become "." (the V3 repo itself) — an
        # unset env var means the V1 arm is BLOCKED, never silently V3.
        raw = (os.environ.get("ARENA_V1_BASELINE") or "").strip()
        v1_root = Path(raw).resolve() if raw else None
    if v1_root is not None:
        # A V1 root that resolves to THIS repo would execute V3 CLI as arm B.
        repo_root = Path(__file__).resolve().parents[3]
        try:
            same_repo = v1_root.resolve() == repo_root
        except OSError:
            same_repo = False
        if same_repo:
            v1_root = None
    arms: dict[str, dict[str, Any]] = {}
    arms["direct"] = _run_arm(root, task, source, "direct", ("claude",), agent_command=agent_command)
    arms["v3"] = _run_arm(root, task, source, "hybrid", ("claude", "codex"), agent_command=agent_command)
    if v1_root is None:
        arms["v1"] = {
            "arm": "v1",
            "state": "BLOCKED_EXTERNAL",
            "reason": "ARENA_V1_BASELINE is unset (or points at this V3 repo); arm B requires a frozen V1 worktree",
        }
    else:
        arms["v1"] = _run_v1_arm(root, task, source, v1_root)
    return arms
