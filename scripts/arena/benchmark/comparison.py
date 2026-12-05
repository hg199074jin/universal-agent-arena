"""Phase R R12 / V7: three-arm comparison harness (Direct / V1 baseline / V3).

The three arms run the SAME frozen task, input bytes and oracle, each in its OWN
root:

- Arm A: V3 product, ``direct`` strategy (single agent).
- Arm B: the REAL V1 baseline CLI, executed from a detached worktree of the
  pinned full SHA. V1 runs its OWN start/wait/freeze/reveal — ``v3_wait`` is
  never used on arm B. Its artifacts are read through a VERSIONED normalizer;
  the V1 tree is never modified and no V3 artifact is passed off as V1.
- Arm C: V3 product, ``hybrid`` strategy.

Synthetic mode is explicit and limited: the harness injects a TEST worker that
writes a real, schema-valid ``result.json`` (tests/support/synthetic_agent.py)
and a TEST judge that freezes a slot-based verdict/scorecard. ``/bin/true`` is
rejected because it produces no business result. Every sample is recorded with
``synthetic: true``.

Scoring is independent of the judge: a normalized claim is matched to the frozen
oracle by normalized statement equality, the adjudication is recorded as real
mappings in a dedicated scoring root, and the numbers come from
``aggregation.evaluate`` — so a third party can recompute them.

A missing V1 environment yields a structured ``BLOCKED_EXTERNAL`` arm record with
the exact commands to reproduce; it never becomes a fabricated baseline.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

V1_BASELINE_SHA = "2a441d38d054b4cfac9c5445514cae7ab7e48e9b"
V1_NORMALIZER_VERSION = "1"
COMPARISON_FORMAT_VERSION = "1"
SYNTHETIC_WORKER = Path(__file__).resolve().parents[3] / "tests" / "support" / "synthetic_agent.py"
ARM_KINDS = {"v3-direct", "v1", "v3-hybrid"}


class ComparisonError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Spec
# --------------------------------------------------------------------------- #
def normalize_text(text: str) -> str:
    """The ONE matching rule of normalizer 1: whitespace-collapsed equality."""
    return " ".join(str(text or "").split())


@dataclass(frozen=True)
class OraclePoint:
    point_id: str
    claim: str


@dataclass(frozen=True)
class FalseClaim:
    claim_id: str
    statement: str


@dataclass(frozen=True)
class ArmSpec:
    name: str
    kind: str
    strategy: str
    workers: tuple[str, ...]
    #: worker → the statements its synthetic result will claim
    statements: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class ComparisonSpec:
    comparison_id: str
    task_text: str
    source: Path
    workspace_type: str
    case_id: str
    case_version: str
    oracle_version: str
    oracle: tuple[OraclePoint, ...]
    false_claims: tuple[FalseClaim, ...]
    arms: tuple[ArmSpec, ...]
    repeats: int
    v1_sha: str
    synthetic: bool
    timeout: int
    spec_hash: str

    @property
    def oracle_points(self) -> list[str]:
        return [point.point_id for point in self.oracle]


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def oracle_hash(spec: ComparisonSpec) -> str:
    canonical = json.dumps(
        [[point.point_id, normalize_text(point.claim)] for point in spec.oracle],
        ensure_ascii=False, separators=(",", ":"),
    )
    return _sha256_bytes(canonical.encode())


def source_hash(source: Path) -> str:
    """Hash of the frozen input bytes (relative path + content), no git needed."""
    digests: list[str] = []
    for path in sorted(Path(source).rglob("*")):
        if path.is_symlink() or not path.is_file():
            continue
        relative = path.relative_to(source).as_posix()
        digests.append(f"{relative}:{_sha256_bytes(path.read_bytes())}")
    return _sha256_bytes("\n".join(digests).encode())


def spec_from_dict(data: dict, *, base_dir: Path) -> ComparisonSpec:
    """Validate and freeze one comparison spec; unknown fields are refused."""
    allowed = {
        "comparison_id", "task", "source", "workspace_type", "case", "oracle",
        "false_claims", "arms", "repeats", "v1_sha", "synthetic", "timeout",
    }
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ComparisonError(f"unknown spec fields: {unknown}")
    if data.get("synthetic") is not True:
        raise ComparisonError(
            "only synthetic comparisons are supported: a real-model arm needs an "
            "explicitly authorized model configuration, which this harness must not "
            "invent (set \"synthetic\": true only for test workers)"
        )
    task_spec = data.get("task")
    if isinstance(task_spec, dict):
        task_text = str(task_spec.get("text") or "")
        if not task_text.strip():
            raise ComparisonError("task.text must be non-empty")
    elif isinstance(task_spec, str):
        task_path = Path(task_spec)
        if not task_path.is_absolute():
            task_path = (Path(base_dir) / task_path).resolve()
        task_text = task_path.read_text(encoding="utf-8")
    else:
        raise ComparisonError("task must be a path string or {\"text\": ...}")
    source = Path(str(data.get("source") or ""))
    if not source.is_absolute():
        source = (Path(base_dir) / source).resolve()
    if not source.is_dir():
        raise ComparisonError(f"source directory does not exist: {source}")
    case = data.get("case") or {}
    for case_field in ("case_id", "version", "oracle_version"):
        if not case.get(case_field):
            raise ComparisonError(f"case.{case_field} is required")
    raw_points = data.get("oracle") or []
    if not raw_points:
        raise ComparisonError("the comparison needs at least one frozen oracle point")
    oracle: list[OraclePoint] = []
    seen: set[str] = set()
    for entry in raw_points:
        point_id = str(entry.get("point_id") or "")
        claim = str(entry.get("claim") or "")
        if not point_id or not claim.strip():
            raise ComparisonError("each oracle point needs point_id and claim")
        if point_id in seen:
            raise ComparisonError(f"duplicate oracle point_id: {point_id}")
        seen.add(point_id)
        oracle.append(OraclePoint(point_id=point_id, claim=claim))
    false_claims = tuple(
        FalseClaim(claim_id=str(entry["claim_id"]), statement=str(entry["statement"]))
        for entry in (data.get("false_claims") or [])
        if entry.get("claim_id") and entry.get("statement")
    )
    raw_arms = data.get("arms") or []
    if not raw_arms:
        raise ComparisonError("at least one arm is required")
    arms: list[ArmSpec] = []
    for entry in raw_arms:
        name = str(entry.get("name") or "").upper()
        kind = str(entry.get("kind") or "")
        if not name:
            raise ComparisonError("each arm needs a name")
        if kind not in ARM_KINDS:
            raise ComparisonError(f"arm {name}: kind must be one of {sorted(ARM_KINDS)}")
        workers = tuple(str(worker) for worker in entry.get("workers") or ())
        if not workers:
            raise ComparisonError(f"arm {name}: at least one worker is required")
        statements = {
            str(worker): tuple(str(item) for item in values or ())
            for worker, values in (entry.get("statements") or {}).items()
        }
        missing = sorted(set(workers) - set(statements))
        if missing:
            raise ComparisonError(
                f"arm {name}: no synthetic statements for worker(s) {missing}"
            )
        strategy = str(entry.get("strategy") or ("direct" if kind == "v3-direct" else "hybrid"))
        if kind == "v1" and len(workers) != 1:
            raise ComparisonError(f"arm {name}: the V1 baseline arm is single-agent")
        arms.append(ArmSpec(
            name=name, kind=kind, strategy=strategy, workers=workers, statements=statements,
        ))
    repeats = int(data.get("repeats", 1))
    if repeats < 1:
        raise ComparisonError("repeats must be >= 1")
    v1_sha = str(data.get("v1_sha") or V1_BASELINE_SHA)
    if len(v1_sha) != 40:
        raise ComparisonError("v1_sha must be a full 40-character commit SHA")
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    comparison_id = str(data.get("comparison_id") or "cmp" + _sha256_bytes(canonical.encode())[:16])
    return ComparisonSpec(
        comparison_id=comparison_id,
        task_text=task_text,
        source=source,
        workspace_type=str(data.get("workspace_type") or "Document"),
        case_id=str(case["case_id"]),
        case_version=str(case["version"]),
        oracle_version=str(case["oracle_version"]),
        oracle=tuple(oracle),
        false_claims=false_claims,
        arms=tuple(arms),
        repeats=repeats,
        v1_sha=v1_sha,
        synthetic=True,
        timeout=int(data.get("timeout", 300)),
        spec_hash=_sha256_bytes(canonical.encode()),
    )


# --------------------------------------------------------------------------- #
# Environment / V1 worktree
# --------------------------------------------------------------------------- #
def _git(args: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True,
        cwd=str(cwd) if cwd else None, timeout=120,
    )


def v1_identity(v1_root: Path, expected_sha: str) -> dict:
    """PROVE the V1 root is the frozen baseline before executing it.

    Full HEAD equality (never a short prefix), clean tree, and the CLI present.
    Returns a record; ``ok`` is False with the exact reason when it is not
    usable — the caller turns that into BLOCKED_EXTERNAL, never a guess.
    """
    root = Path(v1_root)
    record: dict[str, Any] = {"root": str(root), "expected_sha": expected_sha}
    if not root.is_dir():
        record.update(ok=False, reason=f"V1 root does not exist: {root}")
        return record
    head = _git(["rev-parse", "HEAD"], cwd=root)
    record["head"] = head.stdout.strip() if head.returncode == 0 else None
    if head.returncode != 0 or record["head"] != expected_sha:
        record.update(
            ok=False,
            reason=(
                f"V1 HEAD {record['head'] or 'git-unavailable'} is not the frozen "
                f"baseline {expected_sha}"
            ),
        )
        return record
    status = _git(["status", "--porcelain"], cwd=root)
    record["clean"] = status.returncode == 0 and not status.stdout.strip()
    if not record["clean"]:
        record.update(ok=False, reason="V1 worktree is dirty; the baseline must stay untouched")
        return record
    cli = root / "scripts" / "arena.py"
    record["cli"] = str(cli)
    if not cli.is_file():
        record.update(ok=False, reason=f"V1 CLI not found at {cli}")
        return record
    record["ok"] = True
    return record


def create_v1_worktree(
    *, target: Path, sha: str = V1_BASELINE_SHA, repo_root: Path | None = None,
) -> dict:
    """Create a DETACHED worktree of the frozen V1 commit (never modifies it)."""
    repo = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]
    target = Path(target)
    if target.exists():
        raise ComparisonError(f"V1 worktree target already exists: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    proc = _git(["worktree", "add", "--detach", str(target), sha], cwd=repo)
    if proc.returncode != 0:
        raise ComparisonError(
            f"could not create the V1 worktree: {(proc.stderr or proc.stdout).strip()}"
        )
    identity = v1_identity(target, sha)
    if not identity["ok"]:
        raise ComparisonError(identity["reason"])
    return identity


# --------------------------------------------------------------------------- #
# Arm assets
# --------------------------------------------------------------------------- #
def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_arm_assets(arm_root: Path, spec: ComparisonSpec, arm: ArmSpec) -> dict:
    """Per-arm wrapper/config/worker specs — each arm owns its own files."""
    bin_dir = arm_root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wrappers: dict[str, Path] = {}
    for worker in arm.workers:
        worker_spec = arm_root / f"spec-{worker}.json"
        _write_json(worker_spec, {
            "summary": f"synthetic {arm.name} arm result from {worker}",
            "findings": [
                {
                    "statement": statement,
                    "relative_path": "input.md",
                    "locator": "line 1",
                    "excerpt_or_value": statement,
                }
                for statement in arm.statements.get(worker, ())
            ],
        })
        wrapper = bin_dir / f"agent-{worker}.sh"
        wrapper.write_text(
            "#!/bin/sh\n"
            f'export ARENA_SYNTH_SPEC="{worker_spec}"\n'
            f'exec /usr/bin/env python3 "{SYNTHETIC_WORKER}" "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        wrappers[worker] = wrapper
    config = {
        "agents": {
            worker: {"command": str(wrappers[worker]), "enabled": True}
            for worker in arm.workers
        },
        "max_concurrency": 4,
        "workspace_root": str(arm_root / "workspaces"),
        "race_type": "Mission",
    }
    config_path = arm_root / "config.json"
    _write_json(config_path, config)
    return {"config": config_path, "wrappers": wrappers}


# --------------------------------------------------------------------------- #
# Executing arms
# --------------------------------------------------------------------------- #
def _v3_cli(repo_root: Path) -> list[str]:
    return [sys.executable, str(repo_root / "scripts" / "arena.py")]


def _run_cli(
    argv: list[str], *, cwd: Path, env: dict | None = None, timeout: int = 300,
) -> subprocess.CompletedProcess:
    merged = dict(os.environ)
    merged.update(env or {})
    return subprocess.run(
        argv, capture_output=True, text=True, cwd=str(cwd), env=merged, timeout=timeout,
    )


def _run_v3_arm(*, spec: ComparisonSpec, arm: ArmSpec, arm_root: Path) -> dict:
    repo_root = Path(__file__).resolve().parents[3]
    assets = _write_arm_assets(arm_root, spec, arm)
    env = {"PYTHONPATH": str(repo_root / "scripts")}
    started = _run_cli(
        _v3_cli(repo_root) + [
            "start", "--root", str(arm_root), "--task", str(arm_root / "task.md"),
            "--input", str(spec.source), "--config", str(assets["config"]),
            "--workspace-type", spec.workspace_type, "--strategy", arm.strategy,
        ],
        cwd=repo_root, env=env, timeout=spec.timeout,
    )
    if started.returncode != 0:
        return {"state": "START_FAILED", "reason": (started.stderr or started.stdout)[-400:]}
    try:
        run_id = json.loads(started.stdout)["run_id"]
    except (ValueError, KeyError, TypeError):
        return {"state": "START_OUTPUT_UNREADABLE", "reason": started.stdout[-400:]}
    awaited = _run_cli(
        _v3_cli(repo_root) + ["wait", run_id, "--root", str(arm_root), "--timeout", str(spec.timeout)],
        cwd=repo_root, env=env, timeout=spec.timeout + 30,
    )
    return _close_run(
        spec=spec, arm=arm, arm_root=arm_root, run_id=run_id,
        awaited_stdout=awaited.stdout, awaited_rc=awaited.returncode,
        cli=_v3_cli(repo_root), cwd=repo_root, env=env,
    )


def _run_v1_arm(
    *, spec: ComparisonSpec, arm: ArmSpec, arm_root: Path, v1_root: Path,
) -> dict:
    cli = [sys.executable, str(v1_root / "scripts" / "arena.py")]
    env = {"PYTHONPATH": str(v1_root / "scripts")}
    assets = _write_arm_assets(arm_root, spec, arm)
    started = _run_cli(
        cli + [
            "start", "--root", str(arm_root), "--task", str(arm_root / "task.md"),
            "--input", str(spec.source), "--config", str(assets["config"]),
            "--workspace-type", spec.workspace_type,
        ],
        cwd=v1_root, env=env, timeout=spec.timeout,
    )
    if started.returncode != 0:
        return {"state": "V1_START_FAILED", "reason": (started.stderr or started.stdout)[-400:]}
    try:
        run_id = json.loads(started.stdout)["run_id"]
    except (ValueError, KeyError, TypeError):
        return {"state": "V1_OUTPUT_UNREADABLE", "reason": started.stdout[-400:]}
    # V1 NATIVE wait — the baseline's own CLI blocks; v3_wait is never used here.
    awaited = _run_cli(
        cli + ["wait", run_id, "--root", str(arm_root), "--timeout", str(spec.timeout)],
        cwd=v1_root, env=env, timeout=spec.timeout + 30,
    )
    return _close_run(
        spec=spec, arm=arm, arm_root=arm_root, run_id=run_id,
        awaited_stdout=awaited.stdout, awaited_rc=awaited.returncode,
        cli=cli, cwd=v1_root, env=env,
    )


def _close_run(
    *, spec: ComparisonSpec, arm: ArmSpec, arm_root: Path, run_id: str,
    awaited_stdout: str, awaited_rc: int, cli: list[str], cwd: Path, env: dict,
) -> dict:
    """Freeze a synthetic verdict and reveal — the real business terminal states."""
    try:
        awaited = json.loads(awaited_stdout)
    except json.JSONDecodeError:
        return {"state": "WAIT_OUTPUT_UNREADABLE", "reason": awaited_stdout[-400:]}
    state = str(awaited.get("state") or "")
    run_dir = arm_root / "runs" / run_id
    packet_scores = _judge_packet_scores(run_dir)
    if not packet_scores:
        return {
            "state": state,
            "reason": "no candidate packet: the run produced no eligible candidate result",
            "waited": awaited_rc,
        }
    verdict_path = arm_root / "synthetic-verdict.md"
    scorecard_path = arm_root / "synthetic-scorecard.json"
    winner_slot = _pick_winner(packet_scores)
    verdict_path.write_text(
        "Synthetic test judge: slot scores come from the candidate packet only; "
        "no model judged this run.\n",
        encoding="utf-8",
    )
    _write_json(scorecard_path, {
        "verdict": "SYNTHETIC_PASS",
        "winner": winner_slot,
        "scores": packet_scores,
        "quorum": {
            "partial_quorum": len(packet_scores) < 2,
            "ranking_allowed": False,  # a synthetic single-task comparison never ranks
            "requested_count": len(arm.workers),
            "valid_count": len(packet_scores),
        },
        "synthetic": True,
    })
    frozen = _run_cli(
        cli + [
            "freeze", run_id, "--verdict", str(verdict_path),
            "--scorecard", str(scorecard_path), "--root", str(arm_root),
        ],
        cwd=cwd, env=env, timeout=120,
    )
    revealed = None
    if frozen.returncode == 0:
        reveal_proc = _run_cli(
            cli + ["reveal", run_id, "--root", str(arm_root)], cwd=cwd, env=env, timeout=120,
        )
        if reveal_proc.returncode == 0:
            try:
                revealed = json.loads(reveal_proc.stdout)
            except json.JSONDecodeError:
                revealed = None
    return {
        "run_id": run_id,
        "state": state,
        "frozen": frozen.returncode == 0,
        "freeze_error": None if frozen.returncode == 0 else (frozen.stderr or frozen.stdout)[-300:],
        "revealed": bool(revealed),
        "reveal": revealed,
    }


def _judge_packet_scores(run_dir: Path) -> dict[str, int]:
    """Slot scores from the judge packet's candidate copies (never worker ids).

    The synthetic judge sees slot directories only, exactly like a real judge;
    the score is the candidate's finding count (a fixed, test-only rubric).
    """
    scores: dict[str, int] = {}
    packet = Path(run_dir) / "judge" / "packet"
    if not packet.is_dir():
        return scores
    for candidate in sorted(packet.iterdir()):
        if not candidate.is_dir() or not candidate.name.startswith("candidate-"):
            continue
        slot = candidate.name.split("candidate-", 1)[1]
        result_path = candidate / "result.json"
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        scores[slot] = len(result.get("findings") or []) * 10
    return scores


def _pick_winner(scores: dict[str, int]) -> str | None:
    """Highest score; a tie is broken by slot order (fixed, deterministic rule)."""
    if not scores:
        return None
    best = max(scores.values())
    return sorted(slot for slot, score in scores.items() if score == best)[0]


# --------------------------------------------------------------------------- #
# Normalization
# --------------------------------------------------------------------------- #
def normalize_arm(
    run_dir: Path, *, oracle: tuple[OraclePoint, ...],
    false_claims: tuple[FalseClaim, ...],
) -> dict:
    """Versioned converter: V1/V3 artifacts → normalized claims (read-only).

    The normalizer only READS frozen artifacts: the worker's archived result,
    the hash-verified scorecard, the verdict and the blind map. A claim matches
    an oracle point (or a known false claim) by normalized statement equality —
    never by a field the result schema does not have.
    """
    claims: list[dict] = []
    unmatched: list[dict] = []
    point_index = {normalize_text(point.claim): point.point_id for point in oracle}
    false_index = {normalize_text(claim.statement): claim.claim_id for claim in false_claims}
    workers_dir = Path(run_dir) / "workers"
    for worker_dir in sorted(workers_dir.iterdir()) if workers_dir.is_dir() else []:
        if not worker_dir.is_dir():
            continue
        worker = worker_dir.name
        result_path = worker_dir / "snapshot" / "result.json"
        if not result_path.is_file():
            result_path = worker_dir / "result.json"
        try:
            result = json.loads(result_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for finding in result.get("findings") or []:
            statement = str(finding.get("statement") or "")
            normalized = normalize_text(statement)
            claim = {
                "claim_id": f"{worker}:{finding.get('finding_id')}",
                "worker": worker,
                "statement": statement,
                "normalized": normalized,
                "evidence_refs": len(finding.get("evidence_refs") or []),
                "severity": finding.get("severity"),
                "point_id": point_index.get(normalized),
                "false_claim_id": None if normalized in point_index
                else false_index.get(normalized),
            }
            claims.append(claim)
            if not claim["point_id"] and not claim["false_claim_id"]:
                unmatched.append(claim)
    scorecard = _frozen_scorecard(run_dir)
    blind_map = _blind_map(run_dir)
    winner_slot = (scorecard or {}).get("winner")
    return {
        "normalizer_version": V1_NORMALIZER_VERSION,
        "match_rule": "normalized_statement_equality",
        "claims": claims,
        "unmatched_claims": unmatched,
        "scorecard": scorecard,
        "blind_map": blind_map,
        "winner_worker": (blind_map or {}).get(winner_slot) if winner_slot else None,
        "verdict_path": str(Path(run_dir) / "judge" / "verdict.md"),
    }


def _frozen_scorecard(run_dir: Path) -> dict | None:
    """The scorecard, only when it still matches its freeze hash."""
    judge = Path(run_dir) / "judge"
    scorecard_path = judge / "scorecard.json"
    freeze_path = judge / "freeze.json"
    try:
        scorecard = json.loads(scorecard_path.read_text(encoding="utf-8"))
        freeze = json.loads(freeze_path.read_text(encoding="utf-8"))
        digest = _sha256_bytes(scorecard_path.read_bytes())
    except (OSError, json.JSONDecodeError):
        return None
    if freeze.get("scorecard_sha256") != digest:
        return None
    scorecard["freeze_sha256"] = freeze.get("scorecard_sha256")
    scorecard["verdict_sha256"] = freeze.get("verdict_sha256")
    return scorecard


def _blind_map(run_dir: Path) -> dict[str, str] | None:
    try:
        mapping = json.loads((Path(run_dir) / "blind-map.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return mapping if isinstance(mapping, dict) else None


# --------------------------------------------------------------------------- #
# Scoring (writes real mappings/completions, then reads aggregation)
# --------------------------------------------------------------------------- #
def _score_arm(
    scoring_root: Path, spec: ComparisonSpec, *, trial_id: str, run_id: str,
    normalized: dict,
) -> float:
    """Record the oracle adjudication as mappings + ONE explicit completion.

    The verdict is the normalized match against the frozen oracle; it is written
    as a human-equivalent adjudication by the synthetic scorer, so the numbers
    are produced by ``aggregate.evaluate`` and can be recomputed by anyone.
    """
    from arena.benchmark.mappings import (
        complete_evaluation, confirm_mapping, evaluation_key, propose_mapping,
    )

    started = time.monotonic()
    reviewed_hash = oracle_hash(spec)
    points = spec.oracle_points
    confirmed_by_worker: dict[str, list[str]] = {}
    false_by_worker: dict[str, list[str]] = {}
    workers: set[str] = set()
    for claim in normalized.get("claims") or []:
        worker = claim["worker"]
        workers.add(worker)
        if claim.get("point_id"):
            mapping = propose_mapping(
                scoring_root, track_ref=spec.comparison_id, trial=trial_id,
                run_id=run_id, candidate=worker, point_id=claim["point_id"],
                oracle_version=spec.oracle_version, refs=[claim["claim_id"]],
            )
            confirm_mapping(
                scoring_root, mapping_id=mapping["mapping_id"],
                reviewer="synthetic-oracle-scorer", channel="harness",
                reviewed_hash=reviewed_hash,
                reason="normalized statement equals the frozen oracle claim",
            )
            confirmed_by_worker.setdefault(worker, []).append(claim["point_id"])
        elif claim.get("false_claim_id"):
            mapping = propose_mapping(
                scoring_root, track_ref=spec.comparison_id, trial=trial_id,
                run_id=run_id, candidate=worker, false_claim_id=claim["false_claim_id"],
                oracle_version=spec.oracle_version, refs=[claim["claim_id"]],
            )
            confirm_mapping(
                scoring_root, mapping_id=mapping["mapping_id"],
                reviewer="synthetic-oracle-scorer", channel="harness",
                reviewed_hash=reviewed_hash,
                reason="normalized statement equals a known false claim",
            )
            false_by_worker.setdefault(worker, []).append(claim["false_claim_id"])
    for worker in sorted(workers):
        complete_evaluation(
            scoring_root,
            key=evaluation_key(
                cohort="track", track_id=spec.comparison_id, trial_id=trial_id,
                run_id=run_id, candidate_id=worker, oracle_version=spec.oracle_version,
                case_id=spec.case_id,
            ),
            oracle_points=points,
            reviewed_point_ids=points,
            confirmed_point_ids=confirmed_by_worker.get(worker, []),
            confirmed_false_claim_ids=false_by_worker.get(worker, []),
            actor="synthetic-oracle-scorer",
            channel="harness",
            reason="every frozen oracle point reviewed against the normalized claims",
            synthetic=True,
        )
    return round(time.monotonic() - started, 6)


def _evaluation_for(scoring_root: Path, spec: ComparisonSpec) -> dict:
    from arena.benchmark.aggregation import evaluate

    return evaluate(
        scoring_root, oracle_points=spec.oracle_points, cohort="track",
        scope=[spec.comparison_id],
    )


# --------------------------------------------------------------------------- #
# Runtime facts
# --------------------------------------------------------------------------- #
def _runtime_facts(run_dir: Path) -> dict:
    try:
        manifest = json.loads((Path(run_dir) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"duration_seconds": None, "tokens": None, "cost_status": "unknown", "cost_usd": None}
    workers = manifest.get("workers") or {}
    durations = [
        float(worker["elapsed_seconds"])
        for worker in workers.values()
        if isinstance(worker.get("elapsed_seconds"), (int, float))
        and not isinstance(worker.get("elapsed_seconds"), bool)
    ]
    tokens = [
        int((worker.get("usage") or {}).get("total_tokens"))
        for worker in workers.values()
        if isinstance((worker.get("usage") or {}).get("total_tokens"), int)
    ]
    return {
        "duration_seconds": sum(durations) if durations else None,
        "tokens": sum(tokens) if tokens else None,
        # A synthetic run records no cost: unknown, never 0.
        "cost_status": "unknown",
        "cost_usd": None,
    }


# --------------------------------------------------------------------------- #
# The comparison
# --------------------------------------------------------------------------- #
def run_comparison(
    spec: ComparisonSpec,
    *,
    base_root: Path,
    v1_root: Path | None = None,
    v1_worktree: Path | None = None,
    repo_root: Path | None = None,
) -> dict:
    """Run all arms, score them from the frozen oracle, write ONE report."""
    base_root = Path(base_root)
    base_root.mkdir(parents=True, exist_ok=True)
    scoring_root = base_root / "scoring"
    scoring_root.mkdir(parents=True, exist_ok=True)
    artifact = base_root / f"comparison-{spec.comparison_id}.json"
    if artifact.exists():
        raise ComparisonError(
            f"comparison artifact already exists and is never overwritten: {artifact}"
        )
    repo_root = Path(repo_root) if repo_root else Path(__file__).resolve().parents[3]

    if v1_root is not None:
        v1_record = v1_identity(Path(v1_root), spec.v1_sha)
        v1_available = bool(v1_record.get("ok"))
    elif v1_worktree is not None:
        v1_record = create_v1_worktree(
            target=Path(v1_worktree), sha=spec.v1_sha, repo_root=repo_root,
        )
        v1_available = bool(v1_record.get("ok"))
        v1_root = Path(v1_worktree)
    else:
        v1_record = {
            "ok": False,
            "root": None,
            "expected_sha": spec.v1_sha,
            "reason": "no V1 root supplied (--v1-root or --v1-worktree)",
        }
        v1_available = False

    arms: dict[str, Any] = {}
    for arm in spec.arms:
        for repeat in range(1, spec.repeats + 1):
            trial_id = f"{arm.name}-r{repeat}"
            arm_root = base_root / f"arm-{trial_id}"
            arm_root.mkdir(parents=True, exist_ok=True)
            (arm_root / "task.md").write_text(spec.task_text, encoding="utf-8")
            if arm.kind == "v1" and not v1_available:
                arms[trial_id] = {
                    "arm": arm.name,
                    "trial_id": trial_id,
                    "kind": arm.kind,
                    "state": "BLOCKED_EXTERNAL",
                    "reason": v1_record.get("reason") or "V1 baseline unavailable",
                    "blocked": True,
                    "synthetic": True,
                }
                continue
            if arm.kind == "v1":
                record = _run_v1_arm(
                    spec=spec, arm=arm, arm_root=arm_root, v1_root=Path(v1_root),
                )
            else:
                record = _run_v3_arm(spec=spec, arm=arm, arm_root=arm_root)
            record.update({
                "arm": arm.name,
                "trial_id": trial_id,
                "kind": arm.kind,
                "root": str(arm_root),
                "synthetic": True,
            })
            run_id = record.get("run_id")
            if not run_id or not record.get("frozen"):
                record["failures"] = [
                    record.get("reason") or record.get("freeze_error") or "arm did not freeze"
                ]
                arms[trial_id] = record
                continue
            run_dir = arm_root / "runs" / run_id
            normalized = normalize_arm(run_dir, oracle=spec.oracle, false_claims=spec.false_claims)
            review_seconds = _score_arm(
                scoring_root, spec, trial_id=trial_id, run_id=run_id, normalized=normalized,
            )
            record["normalized"] = {
                "normalizer_version": normalized["normalizer_version"],
                "claims": len(normalized["claims"]),
                "matched_points": sorted({
                    claim["point_id"] for claim in normalized["claims"] if claim.get("point_id")
                }),
                "matched_false_claims": sorted({
                    claim["false_claim_id"] for claim in normalized["claims"]
                    if claim.get("false_claim_id")
                }),
                "unmatched": [
                    claim["statement"] for claim in normalized["unmatched_claims"]
                ],
                "judge_winner": normalized["winner_worker"],
                "judge_freeze_sha256": (normalized["scorecard"] or {}).get("freeze_sha256"),
            }
            record["runtime"] = _runtime_facts(run_dir)
            record["artifacts"] = {
                "results": [
                    str(path) for path in sorted((run_dir / "workers").glob("*/snapshot/result.json"))
                ],
                "scorecard": str(run_dir / "judge" / "scorecard.json"),
                "verdict": str(run_dir / "judge" / "verdict.md"),
                "blind_map": str(run_dir / "blind-map.json"),
            }
            record["synthetic_review_seconds"] = review_seconds
            arms[trial_id] = record

    evaluation = _evaluation_for(scoring_root, spec)
    _attach_evaluation(arms, evaluation, spec)
    report = _build_report(spec, arms, evaluation, v1_record, scoring_root)
    _write_json(Path(report["artifact"]), report)
    return report


def _attach_evaluation(arms: dict[str, Any], evaluation: dict, spec: ComparisonSpec) -> None:
    units_by_trial: dict[str, list[dict]] = {}
    for unit in evaluation.get("units") or []:
        units_by_trial.setdefault(unit["trial"], []).append(unit)
    for trial_id, record in arms.items():
        units = units_by_trial.get(trial_id) or []
        if not units:
            continue
        complete = [unit for unit in units if unit["complete"]]
        all_complete = len(complete) == len(units)
        tp = sum(unit["tp"] for unit in units)
        fp = sum(unit["fp"] for unit in units)
        fn = sum(unit["fn"] for unit in complete) if all_complete else None
        record["evaluation"] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": (tp / (tp + fp)) if (tp + fp) else None,
            "recall": (tp / (tp + fn)) if (all_complete and (tp + (fn or 0))) else None,
            "oracle_points": len(spec.oracle),
            "coverage": {
                "units": len(units),
                "complete_units": len(complete),
                "pending_points": sum(unit["pending_points"] for unit in units),
            },
            "candidates": [
                {
                    "worker": unit["candidate"],
                    "tp": unit["tp"],
                    "fp": unit["fp"],
                    "fn": unit["fn"],
                    "precision": unit["precision"],
                    "recall": unit["recall"],
                    "matched_points": unit["confirmed_points"],
                    "false_claims": unit["false_claims"],
                }
                for unit in units
            ],
        }


def _build_report(
    spec: ComparisonSpec,
    arms: dict[str, Any],
    evaluation: dict,
    v1_record: dict,
    scoring_root: Path,
) -> dict:
    blocked = sorted(name for name, record in arms.items() if record.get("blocked"))
    failed = sorted(
        name for name, record in arms.items()
        if not record.get("blocked") and not record.get("evaluation")
    )
    frozen = sorted(name for name, record in arms.items() if record.get("frozen"))
    degradation = None
    scores = {
        name: record["evaluation"]["recall"]
        for name, record in arms.items()
        if record.get("evaluation") and record["evaluation"].get("recall") is not None
    }
    if len(scores) >= 2:
        worst = min(scores, key=lambda name: scores[name])
        best = max(scores, key=lambda name: scores[name])
        if scores[worst] < scores[best]:
            degradation = (
                f"{worst} recall {scores[worst]:.3f} is below "
                f"{best} recall {scores[best]:.3f}"
            )
    limitations = [
        "synthetic workers/judges only: every sample is marked synthetic and no model judged these runs",
        "the judge scorecard uses a fixed test rubric (finding count); the quality numbers come from the independent oracle match",
        "no false-claim oracle is defined unless the spec lists false_claims, so FP stays 0 otherwise",
        "cost is not recorded by synthetic runs: unknown, never 0",
    ]
    if blocked:
        limitations.append(
            "arm(s) BLOCKED_EXTERNAL: " + ", ".join(blocked) + " — see v1.reproduce"
        )
    missing = sorted({
        dimension
        for row in evaluation.get("profiles") or []
        for dimension in row.get("missing_dimensions") or []
    })
    if missing:
        limitations.append(
            "profiles are not ranked: comparison dimensions are not recorded in a "
            "synthetic resolution (" + ", ".join(missing) + ")"
        )
    recompute = (
        f"python3 scripts/arena.py history --cohort track --root {scoring_root} "
        f"--oracle-points {','.join(spec.oracle_points)}  "
        "# lists every arm: per-arm numbers are the units grouped by trial_id"
    )
    artifact = scoring_root.parent / f"comparison-{spec.comparison_id}.json"
    return {
        "comparison_format_version": COMPARISON_FORMAT_VERSION,
        "comparison_id": spec.comparison_id,
        "spec_hash": spec.spec_hash,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "synthetic": True,
        "inputs": {
            "task_sha256": _sha256_bytes(spec.task_text.encode()),
            "source": str(spec.source),
            "source_sha256": source_hash(spec.source),
            "workspace_type": spec.workspace_type,
            "case": {
                "case_id": spec.case_id,
                "version": spec.case_version,
                "oracle_version": spec.oracle_version,
            },
            "oracle": [[point.point_id, point.claim] for point in spec.oracle],
            "oracle_sha256": oracle_hash(spec),
            "false_claims": [[claim.claim_id, claim.statement] for claim in spec.false_claims],
            "repeats": spec.repeats,
        },
        "v1": {
            **v1_record,
            "normalizer_version": V1_NORMALIZER_VERSION,
            "reproduce": (
                f"git worktree add --detach <dir> {spec.v1_sha} && "
                f"python3 <dir>/scripts/arena.py start --root <arm-root> --task <task.md> "
                f"--input <source> --config <config.json> --workspace-type {spec.workspace_type} && "
                f"python3 <dir>/scripts/arena.py wait <run_id> --root <arm-root> && "
                f"python3 <dir>/scripts/arena.py freeze <run_id> --verdict <v.md> "
                f"--scorecard <s.json> --root <arm-root> && "
                f"python3 <dir>/scripts/arena.py reveal <run_id> --root <arm-root>"
            ),
        },
        "arms": arms,
        "summary": {
            "arms": len(arms),
            "arm_names": sorted({record.get("arm") for record in arms.values() if record.get("arm")}),
            "frozen": len(frozen),
            "blocked": len(blocked),
            "failed": len(failed),
            "degradation": degradation,
            "metric_definition_version": evaluation.get("metric_definition_version"),
        },
        "evaluation_snapshot": {
            "unique_contribution": evaluation.get("unique_contribution"),
            "tp": evaluation.get("tp"),
            "fp": evaluation.get("fp"),
            "fn": evaluation.get("fn"),
            "precision": evaluation.get("precision"),
            "recall": evaluation.get("recall"),
            "units_total": evaluation.get("units_total"),
            "units_complete": evaluation.get("units_complete"),
            "status": evaluation.get("status"),
        },
        "scoring_root": str(scoring_root),
        "recompute": recompute,
        "limitations": limitations,
        "artifact": str(artifact),
    }
