from __future__ import annotations

import copy
import hashlib
import json
import signal
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .adapters.agy import AgyAdapter
from .adapters.base import BaseAdapter
from .adapters.claude import ClaudeAdapter
from .adapters.codex import CodexAdapter
from .adapters.opencode import OpenCodeAdapter
from .config import ArenaConfig, ConfigError, config_from_dict, default_config, load_config, select_workers
from .manifest import Run, create_run, update_public_status, update_worker_status
from .process import cancel_process, pid_start_token
from .scheduler import Scheduler, WorkerSpec
from .workspaces import (
    PreparedWorkspace,
    freeze_workspace,
    prepare_build_workspaces,
    prepare_document_workspaces,
    verify_candidate,
)

ADAPTERS: dict[str, type[BaseAdapter]] = {
    "claude": ClaudeAdapter,
    "codex": CodexAdapter,
    "agy": AgyAdapter,
    "opencode": OpenCodeAdapter,
}
TERMINAL_STATES = {"COMPLETED", "FAILED", "PARTIAL", "CANCELLED", "INTERRUPTED", "AWAITING_JUDGE"}


def _atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def _adapter(worker_id: str) -> BaseAdapter:
    return ADAPTERS[worker_id]()


def start_run(
    root: str | Path,
    task_path: str | Path,
    input_path: str | Path,
    config: ArenaConfig | None = None,
    workspace_type: str | None = None,
    review_depth: str | None = None,
    quick: bool = False,
    rotation: int = 0,
    allow_dirty: bool = False,
    preflight_report: dict | None = None,
    config_source: dict | None = None,
) -> str:
    root = Path(root).resolve()
    config = config or default_config()
    config.validate()
    if review_depth not in (None, "Standard"):
        raise ConfigError("Deep review is not implemented in V1; use Standard (documented degradation)")
    if config.model_expectations and preflight_report is None:
        # CLI-only callers may skip the CLI-level preflight; never start without one.
        from .preflight import run_model_preflight

        preflight_report = run_model_preflight(config)
    task_text = Path(task_path).read_text()
    workspace_type = workspace_type or config.workspace_type
    selected = select_workers(config, quick=quick, rotation=rotation)
    run_config = copy.deepcopy(config)
    for name, agent in run_config.agents.items():
        agent.enabled = name in selected
    run = create_run(
        root,
        task_sha256=hashlib.sha256(task_text.encode()).hexdigest(),
        workspace_type=workspace_type,
        config=run_config,
        review_depth=review_depth,
    )
    run.manifest["config_source"] = config_source or {"source": "caller", "path": None}
    if quick:
        rotation_record = {
            "requested": True,
            "rotation": rotation,
            "workers": list(selected),
        }
        try:
            from .storage.catalog import quick_rotation_allocation

            allocation = quick_rotation_allocation(
                Path(root) / "runs",
                list(selected),
                allocation_key=f"quick:{rotation}:{'-'.join(sorted(selected))}",
            )
            rotation_record["rotation_generation_id"] = allocation.payload["rotation_generation_id"]
            rotation_record["allocation_seq"] = allocation.seq
        except Exception as exc:  # rotation is auditable but must not fake success
            rotation_record["rotation_error"] = str(exc)
        run.manifest["quick_rotation"] = rotation_record
    (run.run_dir / "task.md").write_text(task_text)
    (run.run_dir / "task.md").chmod(0o444)
    if preflight_report:
        run.manifest["model_preflight"] = preflight_report
    # T04: requested / configured / observed model evidence are separate facts.
    model_evidence: dict[str, dict] = {}
    for worker_id in selected:
        agent = run_config.agents[worker_id]
        requested = {
            "model": agent.model,
            "effort": agent.effort,
            "source": "agent_config" if (agent.model or agent.effort) else "inherit",
        }
        expectation = (config.model_expectations or {}).get(worker_id)
        configured = {
            "expectation": expectation,
            "preflight": (preflight_report or {}).get(worker_id),
            "source": "model_expectations" if expectation else "not_configured",
        }
        model_evidence[worker_id] = {
            "requested": requested,
            "configured": configured,
            "observed": {"model": None, "provider": None, "reason": "not_yet_observed"},
        }
    run.manifest["model_evidence"] = model_evidence
    for worker_id, evidence in model_evidence.items():
        run.manifest["workers"][worker_id]["model_evidence"] = copy.deepcopy(evidence)
    try:
        if workspace_type == "Document":
            workspaces = prepare_document_workspaces(run.run_dir, input_path, run_config, task_text)
        else:
            workspaces = prepare_build_workspaces(run.run_dir, input_path, run_config, task_text, allow_dirty=allow_dirty)
    except Exception as exc:
        run.manifest["state"] = "FAILED"
        run.manifest["integrity_events"].append({"type": "SETUP_FAILED", "detail": str(exc)})
        run.save_manifest()
        run.save_public_status()
        raise
    runtime = {"run_id": run.manifest["run_id"], "root": str(root), "workers": []}
    for worker_id, workspace in workspaces.items():
        adapter = _adapter(worker_id)
        capability = adapter.probe(run_config.agents[worker_id].command)
        run.manifest["workers"][worker_id]["capability"] = {
            "version": capability.version,
            "path": capability.path,
            "noninteractive": capability.noninteractive,
            "structured_output": capability.structured_output,
            "max_turns": capability.max_turns,
            "budget": capability.budget,
            "timeout": capability.timeout,
        }
        if not capability.path or not capability.noninteractive:
            run.manifest["workers"][worker_id]["status"] = "MISSING"
            run.manifest["workers"][worker_id]["eligible"] = False
            continue
        argv = adapter.build_argv(workspace.cwd, run_config, workspace_type)
        runtime["workers"].append(
            {
                "worker_id": worker_id,
                "cwd": str(workspace.cwd),
                "archive_dir": str(workspace.archive_dir),
                "workspace_type": workspace.workspace_type,
                "task_sha256": workspace.task_sha256,
                "source_root": str(workspace.source_root),
                "source_snapshot": workspace.source_snapshot,
                "source_head": workspace.source_head,
                "prepared_hashes": workspace.prepared_hashes,
                "argv": argv,
                "timeout": run_config.timeouts.agent,
            }
        )
    _atomic_json(run.run_dir / "worker-runtime.json", runtime)
    if workspaces:
        first = next(iter(workspaces.values()))
        run.manifest["source_root"] = str(first.source_root)
        run.manifest["input_manifest"] = first.source_snapshot
        _atomic_json(run.run_dir / "input-manifest.json", first.source_snapshot)
    if not runtime["workers"]:
        from .results import determine_quorum

        run.manifest["quorum"] = determine_quorum(0, len(run.manifest["workers"]))
        run.manifest["state"] = "FAILED"
        run.save_manifest()
        run.save_public_status()
        return run.manifest["run_id"]
    runner = subprocess.Popen(
        [sys.executable, "-I", str(Path(__file__).resolve().parents[1] / "arena.py"), "_run", run.manifest["run_id"], "--root", str(root)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    run.manifest["runner"] = {"pid": runner.pid, "start_token": pid_start_token(runner.pid)}
    threading.Thread(target=runner.wait, daemon=True).start()
    run.manifest["state"] = "RUNNING"
    run.save_manifest()
    run.save_public_status()
    return run.manifest["run_id"]


def load_run(root: str | Path, run_id: str) -> Run:
    root = Path(root)
    run_dir = root / "runs" / run_id
    manifest = json.loads((run_dir / "manifest.json").read_text())
    slot_to_worker = json.loads((run_dir / "progress-map.json").read_text())
    return Run(
        run_dir=run_dir,
        manifest_path=run_dir / "manifest.json",
        public_status_path=run_dir / "public-status.json",
        progress_map_path=run_dir / "progress-map.json",
        manifest=manifest,
        slot_to_worker=slot_to_worker,
    )


def _runner_alive(run: Run) -> bool:
    runner = run.manifest.get("runner") or {}
    pid = runner.get("pid")
    token = runner.get("start_token")
    if not pid or not token:
        return False
    return pid_start_token(pid) == token


def refresh_run_state(run: Run) -> Run:
    if run.manifest.get("state") in {"RUNNING", "STARTING"} and not _runner_alive(run):
        run.manifest["state"] = "INTERRUPTED"
        run.manifest["integrity_events"].append({"type": "RUNNER_INTERRUPTED", "detail": "runner process is no longer alive"})
        run.save_manifest()
        run.save_public_status()
    return run


def status_run(root: str | Path, run_id: str) -> dict[str, Any]:
    run = refresh_run_state(load_run(root, run_id))
    return run.public_status()


def wait_run(root: str | Path, run_id: str, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        status = status_run(root, run_id)
        if status["state"] in TERMINAL_STATES:
            return status
        if time.monotonic() >= deadline:
            return status
        time.sleep(0.5)


def cancel_run(root: str | Path, run_id: str) -> dict[str, Any]:
    run = refresh_run_state(load_run(root, run_id))
    if run.manifest.get("state") in TERMINAL_STATES:
        return run.public_status()
    cleaned = True
    pids_path = run.run_dir / "worker-pids.json"
    try:
        worker_pids = json.loads(pids_path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        worker_pids = {}
    for entry in worker_pids.values():
        if not cancel_process(int(entry.get("pid", 0)), str(entry.get("start_token", ""))):
            cleaned = False
    runner = run.manifest.get("runner") or {}
    if not cancel_process(int(runner.get("pid", 0)), str(runner.get("start_token", ""))):
        cleaned = False
    # Uncertain cleanup must never present as a clean CANCELLED run (T05).
    final_state = "CANCELLED" if cleaned else "INTERRUPTED"
    run.manifest["state"] = final_state
    run.manifest["integrity_events"].append({"type": "CANCEL", "cleanup_verified": cleaned})
    for worker in run.manifest["workers"].values():
        if worker.get("status") not in TERMINAL_STATES:
            worker["status"] = "CANCELLED" if cleaned else "INTERRUPTED"
            worker["eligible"] = False
    run.save_manifest()
    run.save_public_status()
    return run.public_status()


def _cleanup_worker_groups(run: Run) -> None:
    try:
        entries = json.loads((run.run_dir / "worker-pids.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return
    for entry in entries.values():
        cancel_process(int(entry.get("pid", 0)), str(entry.get("start_token", "")))


def run_existing(root: str | Path, run_id: str) -> None:
    run = load_run(root, run_id)
    previous_handlers = {}
    for signum in (signal.SIGTERM, signal.SIGINT, getattr(signal, "SIGHUP", None)):  # SIGHUP is POSIX-only
        if signum is None:
            continue
        def handler(signum, frame, _run=run):
            _cleanup_worker_groups(_run)
            raise SystemExit(128 + signum)
        try:
            previous_handlers[signum] = signal.signal(signum, handler)
        except (OSError, ValueError):
            pass
    runtime = json.loads((run.run_dir / "worker-runtime.json").read_text())
    config = config_from_dict(run.manifest["config"])
    specs: list[WorkerSpec] = []
    workspaces: dict[str, PreparedWorkspace] = {}
    for item in runtime["workers"]:
        worker_id = item["worker_id"]
        workspace = PreparedWorkspace(
            worker_id=worker_id,
            cwd=Path(item["cwd"]),
            archive_dir=Path(item["archive_dir"]),
            workspace_type=item["workspace_type"],
            task_sha256=item["task_sha256"],
            source_root=Path(item["source_root"]),
            source_snapshot=item["source_snapshot"],
            source_head=item.get("source_head"),
            prepared_hashes=item.get("prepared_hashes") or {},
        )
        workspaces[worker_id] = workspace
        adapter = _adapter(worker_id)
        specs.append(
            WorkerSpec(
                worker_id=worker_id,
                cwd=workspace.cwd,
                argv=item["argv"],
                env=adapter.build_env(workspace.cwd, config),
                timeout=item["timeout"],
                adapter=adapter,
                log_dir=workspace.archive_dir,
                pid_file=run.run_dir / "worker-pids.json",
                log_limit_bytes=config.log_limit_bytes,
                log_tail_bytes=config.log_tail_bytes,
            )
        )

    def on_update(worker_id: str, status: str) -> None:
        update_worker_status(run, worker_id, status=status)
        update_public_status(run, state="RUNNING")

    try:
        results = Scheduler(config.max_concurrency).run(specs, on_update=on_update)
    except BaseException:
        _cleanup_worker_groups(run)
        raise
    finally:
        for signum, previous in previous_handlers.items():
            try:
                signal.signal(signum, previous)
            except (OSError, ValueError):
                pass
    success_count = 0
    for result in results:
        worker = run.manifest["workers"][result.worker_id]
        worker.update(
            {
                "status": result.status,
                "returncode": result.returncode,
                "reason": result.reason,
                "elapsed_seconds": result.elapsed_seconds,
                "cleanup_verified": result.cleanup_verified,
                "logs": result.log_paths,
            }
        )
        if result.envelope is not None:
            worker["model"] = getattr(result.envelope, "model", None)
            worker["provider"] = getattr(result.envelope, "provider", None)
            worker["usage"] = getattr(result.envelope, "usage", None)
            worker["final_message"] = getattr(result.envelope, "final_message", "")
            evidence = worker.setdefault("model_evidence", {})
            observed = {"model": worker["model"], "provider": worker["provider"]}
            if observed["model"] is None:
                observed["reason"] = "cli_envelope_not_exposed"
            else:
                observed["source"] = "cli_envelope"
            evidence["observed"] = observed
        try:
            frozen = freeze_workspace(workspaces[result.worker_id])
            verification = verify_candidate(frozen, config)
            worker["verification_status"] = verification["status"]
            worker["verification"] = verification
            _atomic_json(frozen.archive_dir / "verification" / "verification.json", verification)
        except Exception as exc:
            worker["verification_status"] = "INTEGRITY_FAILED"
            run.manifest["integrity_events"].append({"worker": result.worker_id, "type": "FREEZE_FAILED", "detail": str(exc)})
        run.save_manifest()
        run.save_public_status()
    try:
        from .results import finalize_results
        from .judge_packet import build_judge_packet

        quorum = finalize_results(run, root)
        if quorum["valid_count"] == 0:
            update_public_status(run, state="FAILED")
            return
        if quorum["valid_count"] == quorum["requested_count"]:
            update_public_status(run, state="COMPLETED")
        else:
            update_public_status(run, state="PARTIAL")
        build_judge_packet(run, root)
        update_public_status(run, state="AWAITING_JUDGE")
    except Exception as exc:
        run.manifest["integrity_events"].append({"type": "JUDGE_PACKET_FAILED", "detail": str(exc)})
        update_public_status(run, state="FAILED")
