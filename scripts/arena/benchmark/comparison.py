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
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

V1_BASELINE_SHA = "2a441d38d054b4cfac9c5445514cae7ab7e48e9b"
V1_NORMALIZER_VERSION = "2"
COMPARISON_FORMAT_VERSION = "2"
SYNTHETIC_WORKER = Path(__file__).resolve().parents[3] / "tests" / "support" / "synthetic_agent.py"
ARM_KINDS = {"v3-direct", "v1", "v3-hybrid"}

#: CR-009: user-supplied identifiers become path segments (artifact names,
#: ``arm-<trial>`` directories, ``agent-<worker>.py`` wrappers). They must be
#: simple names — no traversal, no separators, no drive characters.
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def _safe_id(value: str, *, what: str) -> str:
    if not SAFE_ID_RE.match(value) or ".." in value:
        raise ComparisonError(f"invalid {what}: {value!r} (must match {SAFE_ID_RE.pattern})")
    return value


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


def spec_from_dict(
    data: dict, *, base_dir: Path, allow_real: bool = False,
) -> ComparisonSpec:
    """Validate and freeze one comparison spec; unknown fields are refused.

    ``allow_real`` is for the HUMAN-IMPORT path: it accepts ``synthetic: false``
    for already-frozen real arm runs. The automatic runner never passes it and
    therefore can never present a real-model result it did not execute.
    """
    allowed = {
        "comparison_id", "task", "source", "workspace_type", "case", "oracle",
        "false_claims", "arms", "repeats", "v1_sha", "synthetic", "timeout",
    }
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ComparisonError(f"unknown spec fields: {unknown}")
    synthetic_flag = data.get("synthetic") is True
    if not synthetic_flag and not allow_real:
        raise ComparisonError(
            "only synthetic comparisons can be executed automatically: a real-model arm "
            "needs an explicitly authorized model configuration, which this harness must "
            "not invent (set \"synthetic\": true only for test workers, or use the "
            "manual import path)"
        )
    if not synthetic_flag and data.get("synthetic") is not False:
        raise ComparisonError("synthetic must be true or false")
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
        name = _safe_id(str(entry.get("name") or "").upper(), what="arm name")
        kind = str(entry.get("kind") or "")
        if not name:
            raise ComparisonError("each arm needs a name")
        if kind not in ARM_KINDS:
            raise ComparisonError(f"arm {name}: kind must be one of {sorted(ARM_KINDS)}")
        workers = tuple(
            _safe_id(str(worker), what=f"arm {name} worker")
            for worker in entry.get("workers") or ()
        )
        if not workers:
            raise ComparisonError(f"arm {name}: at least one worker is required")
        statements = {
            str(worker): tuple(str(item) for item in values or ())
            for worker, values in (entry.get("statements") or {}).items()
        }
        missing = sorted(set(workers) - set(statements))
        if synthetic_flag and missing:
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
    # CR-009: a supplied comparison_id names the artifact file; validate it.
    if data.get("comparison_id"):
        _safe_id(comparison_id, what="comparison_id")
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
        synthetic=synthetic_flag,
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
        # CR-009: worker ids become file names — the resolved targets must
        # stay inside the arm root (spec ids are validated in parse_spec; this
        # containment check also covers programmatic ArmSpec construction).
        worker_spec = arm_root / f"spec-{worker}.json"
        if not worker_spec.resolve().is_relative_to(arm_root.resolve()):
            raise ComparisonError(f"worker id escapes the arm root: {worker!r}")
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
        # A Python launcher rather than a /bin/sh shim: POSIX runs it through the
# shebang, and Windows (which cannot exec a script) runs it through the same
# interpreter that is already executing this comparison. It also drops the
# dependency on a `python3` binary being on PATH.
        wrapper = bin_dir / f"agent-{worker}.py"
        if not wrapper.resolve().is_relative_to(bin_dir.resolve()):
            raise ComparisonError(f"worker id escapes the wrapper bin dir: {worker!r}")
        wrapper.write_text(
            "#!/usr/bin/env python3\n"
            "import os, subprocess, sys\n"
            f"os.environ['ARENA_SYNTH_SPEC'] = {str(worker_spec)!r}\n"
            f"raise SystemExit(subprocess.call([sys.executable, {str(SYNTHETIC_WORKER)!r}] + sys.argv[1:]))\n",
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
        attempt_id = _worker_attempt(run_dir, worker)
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
                "attempt_id": attempt_id,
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
    worker_layer = _classified_layer(
        "worker_raw", claims, oracle=oracle, false_claims=false_claims,
    )
    worker_layer["source"] = "workers/*/(snapshot/)?result.json"
    discovery_layer = _discovery_layer(run_dir, oracle=oracle, false_claims=false_claims)
    final_layer = _final_delivery_layer(
        run_dir, oracle=oracle, false_claims=false_claims,
        scorecard=scorecard, blind_map=blind_map,
    )
    return {
        "normalizer_version": V1_NORMALIZER_VERSION,
        "match_rule": "normalized_statement_equality",
        # Compatibility views (the worker-raw layer). They are NOT the final
        # delivery and must never be scored as one.
        "claims": claims,
        "unmatched_claims": unmatched,
        "scorecard": scorecard,
        "blind_map": blind_map,
        "winner_worker": (blind_map or {}).get(winner_slot) if winner_slot else None,
        "verdict_path": str(Path(run_dir) / "judge" / "verdict.md"),
        # RC10: three separately-bound output layers. Scoring reads ONLY
        # final_delivery; worker_raw and arena_discovery are evidence of what
        # happened upstream, never a substitute for the delivered result.
        "layers": {
            "worker_raw": worker_layer,
            "arena_discovery": discovery_layer,
            "final_delivery": final_layer,
        },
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
# RC10 output layers: worker raw / arena discovery / final delivery
# --------------------------------------------------------------------------- #
def _worker_attempt(run_dir: Path, worker: str) -> str | None:
    manifest = _load_json_object(Path(run_dir) / "manifest.json") or {}
    entry = (manifest.get("workers") or {}).get(worker) or {}
    attempt = entry.get("current_attempt_id") if isinstance(entry, dict) else None
    return str(attempt) if attempt else None


def _file_sha256(path: Path) -> str | None:
    try:
        return _sha256_bytes(Path(path).read_bytes())
    except OSError:
        return None


def _load_json_object(path: Path) -> dict | None:
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _classify_claims(
    claims: list[dict], *,
    oracle: tuple[OraclePoint, ...], false_claims: tuple[FalseClaim, ...],
) -> list[dict]:
    """Attach the exact-match adjudication and a review state to every claim.

    Every actual claim ends in exactly one state: ``mapped`` (an oracle point),
    ``confirmed_false`` (a known false claim), or ``pending``. An unrelated
    claim is NEVER silently dropped and never treated as a false positive — it
    stays pending until a human adjudicates it.
    """
    point_index = {normalize_text(point.claim): point.point_id for point in oracle}
    false_index = {normalize_text(claim.statement): claim.claim_id for claim in false_claims}
    out: list[dict] = []
    for claim in claims:
        item = dict(claim)
        normalized = normalize_text(item.get("statement") or "")
        item["normalized"] = normalized
        if normalized in point_index:
            item["point_id"] = point_index[normalized]
            item["false_claim_id"] = None
            item["review_status"] = "mapped"
        elif normalized in false_index:
            item["point_id"] = None
            item["false_claim_id"] = false_index[normalized]
            item["review_status"] = "confirmed_false"
        else:
            item["point_id"] = None
            item["false_claim_id"] = None
            item["review_status"] = "pending"
        out.append(item)
    return out


def _classified_layer(
    name: str, claims: list[dict], *,
    oracle: tuple[OraclePoint, ...], false_claims: tuple[FalseClaim, ...],
) -> dict:
    classified = _classify_claims(claims, oracle=oracle, false_claims=false_claims)
    pending = [claim for claim in classified if claim["review_status"] == "pending"]
    return {
        "layer": name,
        "available": True,
        "claims": classified,
        "claim_count": len(classified),
        "matched_points": sorted({
            claim["point_id"] for claim in classified if claim.get("point_id")
        }),
        "matched_false_claims": sorted({
            claim["false_claim_id"] for claim in classified
            if claim.get("false_claim_id")
        }),
        "pending_claims": pending,
        "pending_count": len(pending),
    }


def _discovery_layer(
    run_dir: Path, *, oracle: tuple[OraclePoint, ...],
    false_claims: tuple[FalseClaim, ...],
) -> dict:
    """What Arena actually surfaced for review (snapshot, else judge packet).

    This is deliberately NOT the worker archive: a discovery layer proves the
    reviewed/anonymised claim set the arena produced. When neither exists the
    layer is unavailable rather than being back-filled from worker raw output.
    """
    from arena.review.claims import latest_snapshot

    snapshot = latest_snapshot(Path(run_dir))
    if isinstance(snapshot, dict) and snapshot.get("claims"):
        claims = [
            {
                "claim_id": claim.get("claim_id"),
                "worker": None,
                "public_slot": claim.get("public_slot"),
                "statement": claim.get("statement"),
                "snapshot_status": claim.get("status"),
                "evidence_refs": len(claim.get("evidence_refs") or []),
            }
            for claim in snapshot.get("claims") or []
            if isinstance(claim, dict)
        ]
        layer = _classified_layer(
            "arena_discovery", claims, oracle=oracle, false_claims=false_claims,
        )
        layer.update(
            available=True,
            source="review_claim_snapshot",
            artifact_sha256=snapshot.get("snapshot_sha256"),
            snapshot_id=snapshot.get("snapshot_id"),
            snapshot_version=snapshot.get("version"),
        )
        return layer

    packet = Path(run_dir) / "judge" / "packet"
    claims: list[dict] = []
    hashes: dict[str, str] = {}
    if packet.is_dir():
        for candidate in sorted(packet.iterdir()):
            if not candidate.is_dir() or not candidate.name.startswith("candidate-"):
                continue
            slot = candidate.name.split("candidate-", 1)[1]
            result_path = candidate / "result.json"
            result = _load_json_object(result_path)
            if result is None:
                continue
            digest = _file_sha256(result_path)
            if digest:
                hashes[candidate.name] = digest
            for index, finding in enumerate(result.get("findings") or [], start=1):
                if not isinstance(finding, dict):
                    continue
                claims.append({
                    "claim_id": "packet:%s:%s" % (
                        slot, finding.get("finding_id") or finding.get("claim_id") or index
                    ),
                    "worker": None,
                    "public_slot": slot,
                    "statement": str(finding.get("statement") or ""),
                    "evidence_refs": len(finding.get("evidence_refs") or []),
                })
    if not claims:
        return {
            "layer": "arena_discovery",
            "available": False,
            "source": None,
            "reason": "no reviewed claim snapshot or judge packet exists",
            "claims": [],
            "claim_count": 0,
            "pending_claims": [],
            "pending_count": 0,
        }
    layer = _classified_layer(
        "arena_discovery", claims, oracle=oracle, false_claims=false_claims,
    )
    layer.update(
        available=True,
        source="judge_packet",
        artifact_sha256=hashes,
    )
    return layer


def _ready_delivery(run_dir: Path) -> tuple[str, int, dict, Path] | None:
    """The current READY delivery version, proven against its frozen events.

    The event stream (not ``.versions``) names the versions; each record and its
    artifact bytes are re-hashed before the body is read. A hand-edited delivery
    is refused rather than scored.
    """
    from arena.delivery.version import (
        DeliveryError,
        RunContext,
        delivery_version_record,
    )
    from arena.runtime.events import replay

    events_path = Path(run_dir) / "events.jsonl"
    if not events_path.exists():
        return None
    ready: dict[str, list[int]] = {}
    for record in replay(events_path):
        if record.event.get("kind") != "DELIVERY_READY":
            continue
        payload = record.event.get("payload") or {}
        delivery_id = str(payload.get("delivery_id") or "")
        if not delivery_id:
            continue
        ready.setdefault(delivery_id, []).append(int(payload.get("version") or 0))
    if not ready:
        return None
    entries: list[tuple[str, int, dict]] = []
    context = RunContext(Path(run_dir))
    for delivery_id, versions in sorted(ready.items()):
        for version in sorted(set(versions)):
            try:
                record = delivery_version_record(
                    context, delivery_id=delivery_id, version=version,
                )
            except DeliveryError:
                continue
            if not record or record.get("state") not in {"READY", "APPROVED"}:
                continue
            entries.append((delivery_id, version, record))
    if not entries:
        return None
    if len({delivery_id for delivery_id, _, _ in entries}) > 1:
        # Two different final documents are both current: choosing one would
        # invent the delivered result.
        return None
    delivery_id, version, record = max(entries, key=lambda item: item[1])
    artifact = Path(run_dir) / "deliveries" / delivery_id / f"v{version}.json"
    expected = (record.get("artifact_hashes") or {}).get("json_file_sha256")
    if expected and _file_sha256(artifact) != expected:
        return None
    return delivery_id, version, record, artifact


def _final_delivery_layer(
    run_dir: Path, *, oracle: tuple[OraclePoint, ...],
    false_claims: tuple[FalseClaim, ...], scorecard: dict | None,
    blind_map: dict[str, str] | None,
) -> dict:
    """The FINAL delivered claims and their hash — never worker raw output.

    A real READY DeliveryVersion is preferred. V1 has no delivery schema (and a
    synthetic V3 arm may not have run a delivery stage), so the frozen verdict +
    scorecard winner + that winner's frozen result are used through an EXPLICIT
    compatibility mapping; ``is_delivery`` says which happened.
    """
    run_dir = Path(run_dir)
    ready = _ready_delivery(run_dir)
    if ready is not None:
        delivery_id, version, record, artifact = ready
        document = _load_json_object(artifact)
        if document is not None:
            claims = []
            for claim in document.get("body_claims") or []:
                if not isinstance(claim, dict):
                    continue
                slot = claim.get("public_slot")
                worker = (blind_map or {}).get(str(slot)) if slot else None
                claims.append({
                    "claim_id": claim.get("claim_id"),
                    "worker": worker,
                    "attempt_id": _worker_attempt(run_dir, worker) if worker else None,
                    "public_slot": slot,
                    "statement": claim.get("statement"),
                    "amount_decimal": claim.get("amount_decimal"),
                    "evidence_refs": len(claim.get("evidence_refs") or []),
                    "artifact_version": version,
                })
            winner_worker = (blind_map or {}).get(str((scorecard or {}).get("winner")))
            for claim in claims:
                if claim.get("worker") is None and winner_worker:
                    claim["worker"] = winner_worker
                    claim["attempt_id"] = _worker_attempt(run_dir, winner_worker)
            layer = _classified_layer(
                "final_delivery", claims, oracle=oracle, false_claims=false_claims,
            )
            layer.update(
                available=True,
                source="delivery_version",
                is_delivery=True,
                delivery_id=delivery_id,
                delivery_version=version,
                delivery_state=record.get("state"),
                artifact_path=str(artifact),
                artifact_sha256=_file_sha256(artifact),
                winner_worker=winner_worker,
            )
            return layer

    # Compatibility path: the frozen final result the judge/winner selected.
    winner_slot = (scorecard or {}).get("winner")
    if not winner_slot:
        return {
            "layer": "final_delivery",
            "available": False,
            "source": None,
            "reason": "no READY delivery and no frozen scorecard winner",
            "claims": [],
            "claim_count": 0,
            "pending_claims": [],
            "pending_count": 0,
        }
    winner_worker = (blind_map or {}).get(str(winner_slot))
    workers_dir = run_dir / "workers"
    worker_dirs = [
        path for path in sorted(workers_dir.iterdir())
        if path.is_dir()
    ] if workers_dir.is_dir() else []
    if winner_worker is None and len(worker_dirs) == 1:
        winner_worker = worker_dirs[0].name
    if winner_worker is None:
        return {
            "layer": "final_delivery",
            "available": False,
            "source": None,
            "reason": "frozen winner slot has no revealed worker identity",
            "claims": [],
            "claim_count": 0,
            "pending_claims": [],
            "pending_count": 0,
        }
    result_path = workers_dir / winner_worker / "snapshot" / "result.json"
    if not result_path.is_file():
        result_path = workers_dir / winner_worker / "result.json"
    result = _load_json_object(result_path)
    if result is None:
        return {
            "layer": "final_delivery",
            "available": False,
            "source": None,
            "reason": f"frozen winner result is unreadable: {result_path}",
            "claims": [],
            "claim_count": 0,
            "pending_claims": [],
            "pending_count": 0,
        }
    claims = []
    for index, finding in enumerate(result.get("findings") or [], start=1):
        if not isinstance(finding, dict):
            continue
        claims.append({
            "claim_id": "%s:%s" % (
                winner_worker,
                finding.get("finding_id") or finding.get("claim_id") or index,
            ),
            "worker": winner_worker,
            "attempt_id": _worker_attempt(run_dir, winner_worker),
            "public_slot": winner_slot,
            "statement": str(finding.get("statement") or ""),
            "evidence_refs": len(finding.get("evidence_refs") or []),
            "artifact_version": None,
        })
    layer = _classified_layer(
        "final_delivery", claims, oracle=oracle, false_claims=false_claims,
    )
    layer.update(
        available=True,
        source="frozen_verdict_result_compat",
        is_delivery=False,
        fallback_reason=(
            "no READY DeliveryVersion; the frozen scorecard winner's frozen "
            "result is bound explicitly (V1-compatible, not claimed as delivery)"
        ),
        winner_slot=winner_slot,
        winner_worker=winner_worker,
        artifact_path=str(result_path),
        artifact_sha256=_file_sha256(result_path),
        scorecard_freeze_sha256=(scorecard or {}).get("freeze_sha256"),
    )
    return layer


# --------------------------------------------------------------------------- #
# Scoring (writes real mappings/completions, then reads aggregation)
# --------------------------------------------------------------------------- #
SCORING_TRACK_VERSION = "comparison/1"
SCORING_RULE_HASH = "rule:" + _sha256_bytes(
    b"arena.comparison.normalized-statement-equality/1"
)


def _score_arm(
    scoring_root: Path, spec: ComparisonSpec, *, arm_name: str, trial_id: str,
    run_id: str, normalized: dict,
) -> dict:
    """Score the FINAL DELIVERY layer and record it as real mappings/completions.

    Only the delivered (or frozen-final compatibility) claims are adjudicated;
    worker-raw and discovery claims are never promoted to the final result. Every
    claim in the final layer ends mapped, confirmed-false or pending. A pending
    claim means the final result was not fully reviewed, so NO completion is
    written and the unit stays incomplete (no formal precision/recall); the
    pending statements stay in the layer record instead of being dropped.
    """
    from arena.benchmark.mappings import (
        complete_evaluation, confirm_mapping, evaluation_key, propose_mapping,
    )

    started = time.monotonic()
    layer = (normalized.get("layers") or {}).get("final_delivery") or {}
    if not layer.get("available"):
        return {
            "status": "unavailable",
            "reason": layer.get("reason") or "no final delivery layer",
            "seconds": round(time.monotonic() - started, 6),
            "pending_claims": [],
        }
    reviewed_hash = oracle_hash(spec)
    points = spec.oracle_points
    unattributed = [claim for claim in layer.get("claims") or [] if not claim.get("worker")]
    if unattributed:
        return {
            "status": "unavailable",
            "reason": (
                "final delivery claims are not attributable to a revealed worker "
                "(blind identity missing)"
            ),
            "seconds": round(time.monotonic() - started, 6),
            "pending_claims": [],
        }
    grouped: dict[tuple[str, str], list[dict]] = {}
    for claim in layer.get("claims") or []:
        worker = str(claim.get("worker") or "")
        if not worker:
            continue
        attempt = str(claim.get("attempt_id") or "")
        grouped.setdefault((worker, attempt), []).append(claim)
    if not grouped and layer.get("winner_worker"):
        grouped[(str(layer["winner_worker"]), "")] = []
    pending_claims: list[dict] = []
    for (worker, attempt_id), claims in sorted(grouped.items()):
        point_groups: dict[str, list[str]] = {}
        false_groups: dict[str, list[str]] = {}
        pending: list[dict] = []
        for claim in claims:
            claim_id = str(claim.get("claim_id") or "")
            if claim.get("point_id"):
                point_groups.setdefault(str(claim["point_id"]), []).append(claim_id)
            elif claim.get("false_claim_id"):
                false_groups.setdefault(str(claim["false_claim_id"]), []).append(claim_id)
            else:
                pending.append(claim)
        common = {
            "cohort": "track",
            "track_ref": spec.comparison_id,
            "track_version": SCORING_TRACK_VERSION,
            "trial": trial_id,
            "arm": arm_name,
            "case_id": spec.case_id,
            "case_version": spec.case_version,
            "oracle_version": spec.oracle_version,
            "run_id": run_id,
            "attempt_id": attempt_id or None,
            "candidate": worker,
            "rule_hash": SCORING_RULE_HASH,
        }
        # evaluation_key uses the contract's *_id names; mapping rows use the
        # storage names. Both describe the SAME full key — never a shorter one.
        key_fields = {
            "cohort": "track",
            "track_id": spec.comparison_id,
            "track_version": SCORING_TRACK_VERSION,
            "trial_id": trial_id,
            "arm": arm_name,
            "case_id": spec.case_id,
            "case_version": spec.case_version,
            "oracle_version": spec.oracle_version,
            "run_id": run_id,
            "attempt_id": attempt_id or None,
            "candidate_id": worker,
            "rule_hash": SCORING_RULE_HASH,
        }
        for point_id, claim_ids in sorted(point_groups.items()):
            group = sorted(claim_ids)
            mapping = propose_mapping(
                scoring_root,
                point_id=point_id,
                claim_group_ids=group,
                refs=group,
                match_type="claim",
                **common,
            )
            confirm_mapping(
                scoring_root, mapping_id=mapping["mapping_id"],
                reviewer="synthetic-oracle-scorer", channel="harness",
                reviewed_hash=reviewed_hash,
                reason="normalized final-delivery statement equals the frozen oracle claim",
            )
        for false_id, claim_ids in sorted(false_groups.items()):
            group = sorted(claim_ids)
            mapping = propose_mapping(
                scoring_root,
                false_claim_id=false_id,
                claim_group_ids=group,
                refs=group,
                match_type="false_claim",
                **common,
            )
            confirm_mapping(
                scoring_root, mapping_id=mapping["mapping_id"],
                reviewer="synthetic-oracle-scorer", channel="harness",
                reviewed_hash=reviewed_hash,
                reason="normalized final-delivery statement equals a known false claim",
            )
        if pending:
            # A pending claim is an explicit, preserved state. It blocks the
            # completion; it is NEVER counted as a false positive and never
            # silently disappears from the claim space.
            pending_claims.extend({
                "worker": worker,
                "claim_id": claim.get("claim_id"),
                "statement": claim.get("statement"),
                "reason": "not matched to a frozen oracle point or false claim",
            } for claim in pending)
            continue
        expected = sorted(
            str(claim.get("claim_id") or "")
            for claim in claims
            if claim.get("claim_id")
        )
        complete_evaluation(
            scoring_root,
            key=evaluation_key(**key_fields),
            oracle_points=points,
            reviewed_point_ids=points,
            confirmed_point_ids=sorted(point_groups),
            confirmed_false_claim_ids=sorted(false_groups),
            expected_claim_ids=expected,
            reviewed_claim_ids=expected,
            actor="synthetic-oracle-scorer",
            channel="harness",
            reason="every final-delivery claim reviewed against the frozen oracle",
            synthetic=True,
        )
    return {
        "status": "incomplete_pending" if pending_claims else "scored",
        "seconds": round(time.monotonic() - started, 6),
        "pending_claims": pending_claims,
        "candidates": sorted({worker for worker, _ in grouped}),
    }



def _provisional_layer(layer: dict, spec: ComparisonSpec) -> dict:
    """Reviewed-subset counts for a non-final layer, explicitly NOT formal.

    Worker raw output is useful to show what an arm originally produced (the
    "raw TP1/FP1" side of the before/after comparison), but it is not the
    delivered result: it carries no completion, no denominator review and no
    claim authority. The label travels with every number.
    """
    if not layer.get("available"):
        return {"available": False, "reason": layer.get("reason")}
    by_worker: dict[str, dict] = {}
    for claim in layer.get("claims") or []:
        worker = str(claim.get("worker") or "unknown")
        row = by_worker.setdefault(worker, {
            "points": set(), "false_claims": set(), "pending": [],
        })
        if claim.get("point_id"):
            row["points"].add(str(claim["point_id"]))
        elif claim.get("false_claim_id"):
            row["false_claims"].add(str(claim["false_claim_id"]))
        else:
            row["pending"].append(claim.get("claim_id"))
    candidates = {}
    for worker, row in sorted(by_worker.items()):
        tp = len(row["points"])
        fp = len(row["false_claims"])
        fn = max(0, len(spec.oracle) - tp)
        candidates[worker] = {
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": (tp / (tp + fp)) if (tp + fp) else None,
            "recall": (tp / (tp + fn)) if (tp + fn) else None,
            "pending_claims": len(row["pending"]),
            "label": "provisional_worker_raw_not_final",
        }
    return {
        "available": True,
        "label": "provisional_worker_raw_not_final",
        "source": layer.get("source"),
        "claim_count": layer.get("claim_count"),
        "pending_count": layer.get("pending_count"),
        "candidates": candidates,
    }


def _layer_summary(layer: dict) -> dict:
    """One layer as report evidence: hashes, statuses and every claim state."""
    return {
        "available": bool(layer.get("available")),
        "source": layer.get("source"),
        "is_delivery": layer.get("is_delivery"),
        "reason": layer.get("reason") or layer.get("fallback_reason"),
        "claim_count": layer.get("claim_count", 0),
        "matched_points": layer.get("matched_points") or [],
        "matched_false_claims": layer.get("matched_false_claims") or [],
        "pending_count": layer.get("pending_count", 0),
        "pending_claims": [
            {
                "claim_id": claim.get("claim_id"),
                "statement": claim.get("statement"),
            }
            for claim in layer.get("pending_claims") or []
        ],
        "artifact_sha256": layer.get("artifact_sha256"),
        "artifact_path": layer.get("artifact_path"),
        "delivery_id": layer.get("delivery_id"),
        "delivery_version": layer.get("delivery_version"),
        "delivery_state": layer.get("delivery_state"),
        "winner_slot": layer.get("winner_slot"),
        "winner_worker": layer.get("winner_worker"),
        "claims": [
            {
                "claim_id": claim.get("claim_id"),
                "worker": claim.get("worker"),
                "public_slot": claim.get("public_slot"),
                "statement": claim.get("statement"),
                "review_status": claim.get("review_status"),
                "point_id": claim.get("point_id"),
                "false_claim_id": claim.get("false_claim_id"),
            }
            for claim in layer.get("claims") or []
        ],
    }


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
    if not spec.synthetic:
        raise ComparisonError(
            "the automatic runner executes synthetic fixtures only; import real frozen "
            "arms explicitly through the manual import path"
        )
    base_root = Path(base_root)
    base_root.mkdir(parents=True, exist_ok=True)
    scoring_root = base_root / "scoring"
    scoring_root.mkdir(parents=True, exist_ok=True)
    artifact = base_root / f"comparison-{spec.comparison_id}.json"
    if not artifact.resolve().is_relative_to(base_root.resolve()):
        raise ComparisonError(f"comparison_id escapes the base root: {spec.comparison_id!r}")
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
            if not arm_root.resolve().is_relative_to(base_root.resolve()):
                raise ComparisonError(f"arm name escapes the base root: {arm.name!r}")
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
            scoring = _score_arm(
                scoring_root, spec, arm_name=arm.name, trial_id=trial_id,
                run_id=run_id, normalized=normalized,
            )
            record["scoring"] = {
                "status": scoring["status"],
                "reason": scoring.get("reason"),
                "pending_claims": scoring.get("pending_claims") or [],
            }
            record["layers"] = {
                name: _layer_summary(layer)
                for name, layer in (normalized.get("layers") or {}).items()
            }
            record["worker_raw_provisional"] = _provisional_layer(
                (normalized.get("layers") or {}).get("worker_raw") or {}, spec,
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
            record["synthetic_review_seconds"] = scoring["seconds"]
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
            scoring = record.get("scoring") or {}
            if scoring.get("status") in {"unavailable", "incomplete_pending"}:
                record["evaluation"] = {
                    "tp": 0,
                    "fp": 0,
                    "fn": None,
                    "precision": None,
                    "recall": None,
                    "oracle_points": len(spec.oracle),
                    "status": "incomplete" if scoring.get("status") == "incomplete_pending"
                    else "unavailable",
                    "reason": scoring.get("reason"),
                    "coverage": {
                        "units": 0,
                        "complete_units": 0,
                        "pending_points": len(spec.oracle),
                        "pending_claims": len(scoring.get("pending_claims") or []),
                    },
                    "candidates": [],
                }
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
            "precision": (
                (tp / (tp + fp)) if (all_complete and (tp + fp)) else None
            ),
            "recall": (tp / (tp + fn)) if (all_complete and (tp + (fn or 0))) else None,
            "oracle_points": len(spec.oracle),
            "status": "ok" if all_complete else "incomplete",
            "coverage": {
                "units": len(units),
                "complete_units": len(complete),
                "pending_points": sum(unit["pending_points"] for unit in units),
                "pending_claims": len(
                    ((record.get("scoring") or {}).get("pending_claims") or [])
                ),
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


def import_comparison(
    spec: ComparisonSpec,
    *,
    base_root: Path,
    arms: dict[str, dict],
) -> dict:
    """Bind ALREADY-FROZEN real three-arm runs and score them independently.

    This is the human/authorized-operator path: the operator runs the three
    native paths (V3 direct, real V1 CLI, V3 hybrid) under their own approved
    configuration, then supplies each frozen run directory. Nothing is launched
    here, no model is invented, and the report is marked ``synthetic: false``
    only because the SPEC was explicitly created for import.

    Each imported arm must carry a frozen scorecard/verdict (so its final layer
    can be bound) and, for the V1 arm, an identity record whose full HEAD equals
    the spec's pinned full SHA. The identity is an operator attestation; the
    artifact hashes in each layer are re-derived from the files on disk.
    """
    from arena.benchmark.aggregation import evaluate as _evaluate

    if spec.synthetic:
        raise ComparisonError("import is for real frozen arms; this spec is synthetic")
    base_root = Path(base_root)
    base_root.mkdir(parents=True, exist_ok=True)
    scoring_root = base_root / "scoring"
    scoring_root.mkdir(parents=True, exist_ok=True)
    artifact = base_root / f"comparison-{spec.comparison_id}.json"
    if not artifact.resolve().is_relative_to(base_root.resolve()):
        raise ComparisonError(f"comparison_id escapes the base root: {spec.comparison_id!r}")
    if artifact.exists():
        raise ComparisonError(
            f"comparison artifact already exists and is never overwritten: {artifact}"
        )
    records: dict[str, Any] = {}
    v1_heads: dict[str, str] = {}
    for arm in spec.arms:
        entry = arms.get(arm.name)
        if not isinstance(entry, dict):
            raise ComparisonError(f"arm {arm.name}: no imported frozen run supplied")
        run_dir = Path(str(entry.get("run_dir") or "")).resolve()
        if not run_dir.is_dir():
            raise ComparisonError(f"arm {arm.name}: run directory does not exist: {run_dir}")
        identity = entry.get("identity") or {}
        if arm.kind == "v1":
            head = str(identity.get("head") or "")
            if head != spec.v1_sha:
                raise ComparisonError(
                    f"arm {arm.name}: V1 identity head {head or 'missing'} is not the "
                    f"pinned full SHA {spec.v1_sha}"
                )
            v1_heads[arm.name] = head
        normalized = normalize_arm(
            run_dir, oracle=spec.oracle, false_claims=spec.false_claims,
        )
        manifest = _load_json_object(run_dir / "manifest.json") or {}
        run_id = str(manifest.get("run_id") or run_dir.name)
        trial_id = f"{arm.name}-imported"
        scoring = _score_arm(
            scoring_root, spec, arm_name=arm.name, trial_id=trial_id,
            run_id=run_id, normalized=normalized,
        )
        records[trial_id] = {
            "arm": arm.name,
            "trial_id": trial_id,
            "kind": arm.kind,
            "state": "IMPORTED_FROZEN",
            "root": str(run_dir),
            "synthetic": False,
            "imported": True,
            "identity": identity,
            "frozen": bool((normalized.get("scorecard") or {}).get("winner")),
            "normalized": {
                "normalizer_version": normalized["normalizer_version"],
                "claims": len(normalized["claims"]),
            },
            "scoring": {
                "status": scoring["status"],
                "reason": scoring.get("reason"),
                "pending_claims": scoring.get("pending_claims") or [],
            },
            "layers": {
                name: _layer_summary(layer)
                for name, layer in (normalized.get("layers") or {}).items()
            },
            "worker_raw_provisional": _provisional_layer(
                (normalized.get("layers") or {}).get("worker_raw") or {}, spec,
            ),
            "synthetic_review_seconds": scoring["seconds"],
        }
    evaluation = _evaluate(
        scoring_root, oracle_points=spec.oracle_points, cohort="track",
        scope=[spec.comparison_id],
    )
    _attach_evaluation(records, evaluation, spec)
    v1_record = {
        "imported": True,
        "ok": bool(v1_heads) and all(head == spec.v1_sha for head in v1_heads.values()),
        "expected_sha": spec.v1_sha,
        "heads": v1_heads,
        "reason": None if v1_heads else "no V1 arm was imported",
    }
    report = _build_report(spec, records, evaluation, v1_record, scoring_root)
    report["mode"] = "imported_frozen"
    report["synthetic"] = False
    _write_json(Path(report["artifact"]), report)
    return report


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
    limitations = []
    if spec.synthetic:
        limitations.extend([
            "synthetic workers/judges only: every sample is marked synthetic and no model judged these runs",
            "the judge scorecard uses a fixed test rubric (finding count); the quality numbers come from the independent oracle match",
            "no false-claim oracle is defined unless the spec lists false_claims, so FP stays 0 otherwise",
            "cost is not recorded by synthetic runs: unknown, never 0",
        ])
    else:
        limitations.extend([
            "imported frozen real arm runs: results come from the operator's authorized native executions",
            "the V1 identity is an operator attestation bound to the pinned full SHA; artifact hashes are re-derived locally",
            "no false-claim oracle is defined unless the spec lists false_claims, so FP stays 0 otherwise",
            "real human review of the oracle is required before these numbers are a real-model quality claim",
        ])
    if blocked:
        limitations.append(
            "arm(s) BLOCKED_EXTERNAL: " + ", ".join(blocked) + " — see v1.reproduce"
        )
    fallback_arms = sorted(
        name for name, record in arms.items()
        if ((record.get("layers") or {}).get("final_delivery") or {}).get("source")
        == "frozen_verdict_result_compat"
    )
    if fallback_arms:
        limitations.append(
            "final_delivery uses the explicit frozen-verdict/result compatibility "
            "mapping (not a READY DeliveryVersion) for: " + ", ".join(fallback_arms)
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
        "synthetic": bool(spec.synthetic),
        "mode": "synthetic_execution" if spec.synthetic else "imported_frozen",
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
            "oracle_state": evaluation.get("oracle_state"),
            "reviewed_subset": evaluation.get("reviewed_subset"),
            "final_delivery_sources": {
                name: ((record.get("layers") or {}).get("final_delivery") or {}).get("source")
                for name, record in arms.items()
            },
        },
        "scoring_root": str(scoring_root),
        "recompute": recompute,
        "limitations": limitations,
        "artifact": str(artifact),
    }
