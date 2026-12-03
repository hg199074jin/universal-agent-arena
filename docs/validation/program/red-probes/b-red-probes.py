#!/usr/bin/env python3
"""A01.2 RED probes for B01-B09 (V1.5 pre-checks).

Run:  PYTHONPATH=scripts python3 docs/validation/program/red-probes/b-red-probes.py
Prints one line per probe: PASS (behaviour already correct) or RED (defect reproduced).
These probes are A01 evidence; TDD GREEN versions land with A02 fixes.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from arena.config import ArenaConfig, AgentConfig, default_config, resolve_config, select_workers
from arena.manifest import create_run
from arena.preflight import PreflightError, run_model_preflight
from arena.results import finalize_results, parse_worker_result
from arena.runner import start_run
from arena.schema import load_worker_schema, validate_worker_result
from arena.scheduler import Scheduler, WorkerSpec

ROOT = Path(__file__).resolve().parents[4]
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
SCHEMA = ROOT / "schemas" / "worker-result.schema.json"

results: list[tuple[str, str, str]] = []


def probe(bid: str, name: str, fn):
    try:
        ok, detail = fn()
    except Exception as exc:  # probe crash itself is RED evidence
        ok, detail = False, f"{type(exc).__name__}: {exc}"
    results.append((bid, "PASS" if ok else "RED", detail))
    print(f"[{bid}] {'PASS' if ok else 'RED'} - {name}: {detail}")


def valid_result(summary="supported"):
    return {
        "schema_version": "1.0",
        "summary": summary,
        "findings": [],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }


def build_result():
    result = valid_result()
    result["changed_files"] = ["invoice.py"]
    result["tests"] = {"summary": "unit tests", "commands": ["python3 -m unittest"], "self_reported": True}
    return result


def b01a_not_verified_build():
    """Build worker SUCCESS + valid JSON + independent verification NOT_VERIFIED must not be eligible."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        run = create_run(root, task_sha256="a" * 64, workspace_type="Build")
        run.manifest["workspace_type"] = "Build"
        snap = run.run_dir / "workers/claude/snapshot"
        snap.mkdir(parents=True)
        (snap / "result.json").write_text(json.dumps(build_result()))
        run.manifest["workers"]["claude"].update(
            {"status": "SUCCESS", "verification_status": "NOT_VERIFIED", "cleanup_verified": True, "eligible": True}
        )
        run.save_manifest()
        finalize_results(run, root)
        return run.manifest["workers"]["claude"]["eligible"] is False, f"eligible={run.manifest['workers']['claude']['eligible']}"


def b01b_cleanup_uncertain():
    """cleanup_verified=false with valid JSON must not be eligible (single eligibility function)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        run = create_run(root, task_sha256="a" * 64, workspace_type="Document")
        snap = run.run_dir / "workers/claude/snapshot"
        snap.mkdir(parents=True)
        (snap / "result.json").write_text(json.dumps(valid_result()))
        run.manifest["workers"]["claude"].update({"status": "SUCCESS", "verification_status": "OK", "cleanup_verified": False, "eligible": True})
        run.save_manifest()
        finalize_results(run, root)
        return run.manifest["workers"]["claude"]["eligible"] is False, f"eligible={run.manifest['workers']['claude']['eligible']}"


def b02_config_precedence():
    """Explicit > ARENA_CONFIG > repo agents.local.json > defaults (entry-level resolver)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        env_cfg = root / "env-config.json"
        env_cfg.write_text(json.dumps({"max_concurrency": 2}))
        explicit_cfg = root / "explicit-config.json"
        explicit_cfg.write_text(json.dumps({"max_concurrency": 1}))
        repo_cfg = root / "config" / "agents.local.json"
        repo_cfg.parent.mkdir()
        repo_cfg.write_text(json.dumps({"max_concurrency": 3}))
        env_resolved = resolve_config(root=root, env={"ARENA_CONFIG": str(env_cfg)})
        if env_resolved.source != "env" or env_resolved.config.max_concurrency != 2:
            return False, f"env precedence broken: {env_resolved.source}/{env_resolved.config.max_concurrency}"
        explicit_resolved = resolve_config(explicit_cfg, root=root, env={"ARENA_CONFIG": str(env_cfg)})
        if explicit_resolved.source != "explicit" or explicit_resolved.config.max_concurrency != 1:
            return False, "explicit precedence broken"
        local_resolved = resolve_config(root=root, env={})
        if local_resolved.source != "repo_local" or local_resolved.config.max_concurrency != 3:
            return False, "repo-local precedence broken"
        return True, "explicit>env>repo_local>default all honored"


def b03_preflight_default_check_only():
    """Default preflight must not modify global CLI config files."""
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        codex_home = home / ".codex"
        codex_home.mkdir()
        cfg = codex_home / "config.toml"
        cfg.write_text('model = "old-model"\nmodel_reasoning_effort = "low"\n')
        old = os.environ.get("CODEX_HOME")
        os.environ["CODEX_HOME"] = str(codex_home)
        try:
            try:
                run_model_preflight(ArenaConfig(model_expectations={"codex": {"model": "new-model"}}))
            except PreflightError:
                pass  # default check-only blocks, which is correct
            if cfg.read_text() != 'model = "old-model"\nmodel_reasoning_effort = "low"\n':
                return False, f"check-only preflight wrote to global config: {cfg.read_text()!r}"
            repaired = run_model_preflight(
                ArenaConfig(model_expectations={"codex": {"model": "new-model"}}), repair=True
            )
            if repaired["codex"]["status"] != "fixed":
                return False, f"authorized repair failed: {repaired['codex']['status']}"
            if 'model = "new-model"' not in cfg.read_text():
                return False, "authorized repair did not update the key"
        finally:
            if old is None:
                os.environ.pop("CODEX_HOME", None)
            else:
                os.environ["CODEX_HOME"] = old
        return True, "default check-only; explicit repair applies with backup"


def b04_three_layer_model_evidence():
    """Run record must separate requested/configured/observed model evidence."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        source = root / "source"
        source.mkdir()
        (source / "input.md").write_text("synthetic input\n")
        task = root / "TASK.md"
        task.write_text("# Task\nReturn the required JSON.\n")
        cfg = default_config()
        cfg.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        run_id = start_run(root, task, source, config=cfg, workspace_type="Document")
        manifest = json.loads((root / "runs" / run_id / "manifest.json").read_text())
        evidence = (manifest.get("workers", {}).get("claude", {}) or {}).get("model_evidence", {})
        has_layers = all(k in evidence for k in ("requested", "configured", "observed"))
        observed = evidence.get("observed", {})
        unknown_is_honest = observed.get("model") is None and observed.get("reason") == "not_yet_observed" or observed.get("source") == "cli_envelope"
        if has_layers and unknown_is_honest:
            return True, "requested/configured/observed recorded separately"
        return False, f"model_evidence incomplete: {json.dumps(evidence)[:200]}"


def large_argv(mode: str):
    return [sys.executable, "-I", str(ROOT / "tests" / "fixtures" / "fake-cli" / "fake_cli.py"), "--mode", mode]


def b05_bounded_log_read():
    """Scheduler must not read unbounded logs into memory (bounded to log_limit)."""
    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp)
        read_sizes: list[int] = []
        real_read_text = Path.read_text

        def spy(self, *a, **k):
            data = real_read_text(self, *a, **k)
            read_sizes.append(len(data))
            return data

        spec = WorkerSpec(worker_id="w", cwd=workspace, argv=large_argv("large"), env=os.environ.copy(), timeout=30)
        with patch("pathlib.Path.read_text", spy):
            out = Scheduler(max_concurrency=1).run([spec])[0]
        max_read = max(read_sizes) if read_sizes else 0
        bounded_tail = len(out.stdout_tail) <= spec.log_tail_bytes
        if out.stdout_bytes > 100_000 and bounded_tail and max_read <= spec.log_limit_bytes:
            return True, f"150KB output -> bounded tail {len(out.stdout_tail)}B, full reads {max_read}B"
        return False, f"unbounded read/tail: bytes={out.stdout_bytes} tail={len(out.stdout_tail)} read={max_read}"


def b06_stable_slots():
    """Public slot must be stable from creation through judge packet; progress vs blind map must match."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        run = create_run(root, task_sha256="b" * 64, workspace_type="Document")
        (run.run_dir / "task.md").write_text("# Task\nReview.\n")
        progress = json.loads((run.run_dir / "progress-map.json").read_text())
        from arena.judge_packet import build_judge_packet
        for worker_id in ("claude", "codex"):
            snap = run.run_dir / "workers" / worker_id / "snapshot"
            snap.mkdir(parents=True)
            (snap / "result.json").write_text(json.dumps(valid_result()))
            run.manifest["workers"][worker_id].update({"status": "SUCCESS", "eligible": True})
        run.save_manifest()
        build_judge_packet(run, root)
        blind = json.loads((run.run_dir / "blind-map.json").read_text())
        compared = {w: (slot_for(progress, w), slot_for(blind, w)) for w in blind.values()}
        for w, (progress_slot, blind_slot) in compared.items():
            if progress_slot != blind_slot:
                return False, f"worker {w}: creation slot {progress_slot} != judge slot {blind_slot} (slots unstable)"
        return True, "slot mapping identical for all eligible workers"


def slot_for(mapping, worker):
    return next(s for s, w in mapping.items() if w == worker)


def b08_size_limits():
    """Schema must reject oversized results and escaped changed_files paths."""
    schema = load_worker_schema(SCHEMA)
    try:
        validate_worker_result({**valid_result(), "summary": "x" * (2 * 1024 * 1024)}, schema)
        too_big_accepted = True
    except Exception:
        too_big_accepted = False
    try:
        validate_worker_result({**build_result(), "changed_files": ["../../etc/passwd"]}, schema)
        escaped_accepted = True
    except Exception:
        escaped_accepted = False
    if not (too_big_accepted or escaped_accepted):
        return True, "limits enforced"
    return False, f"size limits missing (big accepted={too_big_accepted}, path escape accepted={escaped_accepted})"


def main():
    print(f"baseline HEAD: {__import__('subprocess').run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, cwd=ROOT).stdout.strip()}")
    probe("B01a", "NOT_VERIFIED Build must be ineligible", b01a_not_verified_build)
    probe("B01b", "cleanup_verified=false must be ineligible", b01b_cleanup_uncertain)
    probe("B02", "config precedence env/local honored", b02_config_precedence)
    probe("B03", "preflight default check-only", b03_preflight_default_check_only)
    probe("B04", "three-layer model evidence", b04_three_layer_model_evidence)
    probe("B05", "bounded log reads", b05_bounded_log_read)
    probe("B06", "stable anonymous slots", b06_stable_slots)
    probe("B08", "result size/path limits", b08_size_limits)
    print("\nSummary:")
    for bid, status, _ in results:
        print(f"  {bid}: {status}")
    reds = [bid for bid, status, _ in results if status == "RED"]
    print(f"RED reproduced: {', '.join(reds) if reds else 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
