from __future__ import annotations

import copy
import hashlib
import json
import math
import re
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
from .adapters.grok import GrokAdapter
from .adapters.opencode import OpenCodeAdapter
from .adapters.pi import PiAdapter
from .adapters.stepcode import StepCodeAdapter
from .config import ArenaConfig, ConfigError, config_from_dict, default_config, load_config, select_workers
from .manifest import Run, create_run, update_public_status, update_worker_status
from .process import cancel_process, pid_start_token
from .scheduler import Scheduler, WorkerResult, WorkerSpec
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
    "grok": GrokAdapter,
    "agy": AgyAdapter,
    "opencode": OpenCodeAdapter,
    "pi": PiAdapter,
    "stepcode": StepCodeAdapter,
}
TERMINAL_STATES = {
    "COMPLETED", "FAILED", "PARTIAL", "CANCELLED", "INTERRUPTED", "AWAITING_JUDGE",
    "AWAITING_INTEGRATION", "INTEGRATION_REJECTED",
}
# States whose ONLY producer is the in-flight runner process. A dead runner in
# one of these left real work unfinished, so conservative recovery may mark the
# run INTERRUPTED. Later states (JUDGING/VERDICT_FROZEN) mean the producer
# already delivered its output and the run is waiting on an operator; those are
# never orphaned by a liveness probe (F-R05b).
_ORPHANABLE_STATES = {"QUEUED", "RUNNING", "CANDIDATES_FROZEN", "VERIFYING"}

# GA-003: production attempt outcomes MUST pass the canonical attempt machine.
_ATTEMPT_STATE_BY_STATUS = {
    "SUCCESS": "SUCCEEDED",
    "SUCCEEDED": "SUCCEEDED",
    "FAILED": "FAILED",
    "BLOCKED": "BLOCKED",
    "TIMEOUT": "TIMEOUT",
    "CANCELLED": "CANCELLED",
    "INTERRUPTED": "INTERRUPTED",
}


def _atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    tmp.chmod(0o600)
    os.replace(tmp, path)


def _adapter(worker_id: str) -> BaseAdapter:
    return ADAPTERS[worker_id]()


def _set_run_state(run: Run, state: str, *, reason: str | None = None) -> None:
    """R01 single run-state write path: manifest compatibility view + authoritative event.

    Every EXTERNAL-VISIBLE run-state mutation must flow through here so the event
    stream stays the business truth and refresh_run_state never flaps a live
    run's state back and forth. State-machine-invalid edges (legacy compat,
    e.g. cancel/lease-stale fallbacks) still land in the manifest but are
    recorded as STATE_WRITE_UNVALIDATED — never written silently.
    """
    from .runtime import lifecycle

    if run.manifest.get("state") == state:
        return
    try:
        lifecycle.transition_run(run, state, reason=reason)
        return
    except Exception as exc:
        # Machine-external compat states (AWAITING_JUDGE / AWAITING_INTEGRATION)
        # land in the public view only; run_state stays canonical (derived from
        # events) so the authority never diverges. The unvalidated write is
        # RECORDED but never vetoes eligibility (it is a view note, not an
        # integrity failure).
        note = {
            "type": "STATE_WRITE_UNVALIDATED",
            "state": state,
            "detail": f"{state}: {exc}",
        }
        run.manifest.setdefault("compat_state_events", []).append(note)
    run.manifest["state"] = state
    run.save_manifest()
    run.save_public_status()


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
    pack_ref: str | None = None,
) -> str:
    root = Path(root).resolve()
    # Normalize the EFFECTIVE review depth onto a private config copy BEFORE
    # validate(): CLI/Web entry points pass --review-depth/Deep as a keyword
    # argument; without this a debate+Deep start crashes on validate and
    # review/team/hybrid+Deep freezes a Standard plan hash (C-T01 mismatch).
    config = copy.deepcopy(config or default_config())
    if review_depth not in (None, "Standard", "Deep"):
        raise ConfigError("review_depth must be Standard or Deep")
    if review_depth is not None:
        config.review_depth = review_depth
    config.validate()
    # CR-030: the former "Deep requires review/debate/team/hybrid" guard here
    # was dead — config.validate() one line above already refuses team/hybrid
    # Deep with the stricter frozen set {review, debate}.
    if config.review_depth == "Standard" and config.strategy == "debate":
        raise ConfigError("debate strategy requires review_depth=Deep")
    from .preflight import run_contract_preflight

    contract_preflight = run_contract_preflight(config)
    if config.model_expectations and preflight_report is None:
        # CLI-only callers may skip the CLI-level preflight; never start without one.
        from .preflight import run_model_preflight

        preflight_report = run_model_preflight(config)
    task_text = Path(task_path).read_text(encoding="utf-8")
    workspace_type = workspace_type or config.workspace_type
    selected = select_workers(config, quick=quick, rotation=rotation)
    # CR-026: an enabled agent with no registered adapter must be refused
    # BEFORE create_run() — otherwise the run directory is created and then
    # _adapter(worker_id) crashes with a bare KeyError, leaking a half-built
    # run the recovery paths then have to explain.
    unknown = [name for name in selected if name not in ADAPTERS]
    if unknown:
        raise ConfigError(
            "enabled agent(s) have no registered adapter: " + ", ".join(sorted(unknown))
        )
    for name, agent in config.agents.items():
        agent.enabled = name in selected
    run_config = config
    run = create_run(
        root,
        task_sha256=hashlib.sha256(task_text.encode()).hexdigest(),
        workspace_type=workspace_type,
        config=run_config,
        review_depth=review_depth,
    )
    run.manifest["config_source"] = config_source or {"source": "caller", "path": None}
    run.manifest["delivery_strategy"] = run_config.delivery_strategy
    # CR-015: a replay must honor the same dirty-Build authorization the
    # original run was started with.
    run.manifest["allow_dirty"] = bool(allow_dirty)
    run.manifest["model_contract_preflight"] = contract_preflight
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
    (run.run_dir / "task.md").write_text(task_text, encoding="utf-8", newline="\n")
    (run.run_dir / "task.md").chmod(0o444)
    if preflight_report:
        run.manifest["model_preflight"] = preflight_report
    # T04: requested / configured / observed model evidence are separate facts.
    model_evidence: dict[str, dict] = {}
    for worker_id in selected:
        agent = run_config.agents[worker_id]
        adapter = _adapter(worker_id)
        requested = {
            "model": adapter.selected_model(run_config),
            "effort": adapter.selected_effort(run_config),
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
    # BA03: review strategy is frozen with the run (race keeps Gate A semantics).
    run.manifest["strategy"] = run_config.strategy
    # Phase C (C-T01): freeze the execution plan fingerprint with the run.
    from .strategy.planner import build_execution_plan
    from .workspaces import content_input_hash

    # S20: the plan cites the EXACT pack hash that is injected below, and the
    # selection is resolved once so plan and workspace cannot disagree.
    pack_selection = None
    if pack_ref:
        from .strategy.taskpacks import resolve_pack

        pack_selection = resolve_pack(root, pack_ref)
    try:
        execution_plan = build_execution_plan(
            task_text=task_text,
            input_hash=content_input_hash(input_path, workspace_type=workspace_type or run_config.workspace_type),
            workspace_type=workspace_type or run_config.workspace_type,
            race_type=run_config.race_type,
            review_depth=run_config.review_depth,
            strategy=run_config.strategy,
            permissions={},
            limits={},
            risk=None,
            pack_ref=pack_ref,
            pack_hash=pack_selection[1]["pack_hash"] if pack_selection else None,
            strategy_budget=getattr(run_config, "strategy_budget", {}),
        )
    except Exception:  # planning must never block a run start
        execution_plan = None
    if execution_plan and run_config.strategy in {"team", "hybrid"}:
        # DAG enrichment: one node per enabled worker (agent_ref binds the
        # worker), same baseline_group so hybrid candidates stay comparable
        # and wave mapping resolves at execution time.
        enabled_ids = [wid for wid, agent in run_config.agents.items() if getattr(agent, "enabled", False)]
        if enabled_ids:
            nodes = [
                {
                    "node_id": f"n{index}",
                    "role": "worker",
                    "task_ref": "default",
                    "dependencies": [],
                    "agent_ref": worker_id,
                    "baseline_group": "baseline",
                }
                for index, worker_id in enumerate(enabled_ids, start=1)
            ]
            execution_plan["nodes"] = nodes
    if execution_plan:
        # RC09: bind the canonical role plan to the ACTUAL adapters selected
        # for this run. The binding sits beside plan_hash/role_plan_hash; every
        # executor consumes the same frozen role list.
        role_plan = execution_plan.get("role_plan") or {}
        enabled_ids = [wid for wid, agent in run_config.agents.items() if getattr(agent, "enabled", False)]
        bindings: dict[str, str] = {}
        for index, worker_id in enumerate(enabled_ids, start=1):
            if index > int(role_plan.get("max_workers") or 0):
                break
            bindings[f"worker-{index}"] = worker_id
        for node in role_plan.get("nodes") or []:
            if node.get("role") != "worker":
                bindings[str(node.get("node_id"))] = str(node.get("adapter"))
        execution_plan["adapter_bindings"] = bindings
        execution_plan["worker_count"] = len(enabled_ids)
    # Full plan (incl. nodes) is frozen: team/hybrid execution needs the DAG,
    # while plan_hash/policy_hash keep the canonical fingerprint intact.
    run.manifest["execution_plan"] = execution_plan
    from .runtime import lifecycle

    lifecycle.transition_run(run, "PREFLIGHT", reason="config_validated")
    try:
        if workspace_type == "Document":
            workspaces = prepare_document_workspaces(run.run_dir, input_path, run_config, task_text)
        else:
            workspaces = prepare_build_workspaces(run.run_dir, input_path, run_config, task_text, allow_dirty=allow_dirty)
    except Exception as exc:
        _set_run_state(run, "FAILED", reason="setup_failed")
        run.manifest["integrity_events"].append({"type": "SETUP_FAILED", "detail": str(exc)})
        run.save_manifest()
        run.save_public_status()
        raise
    # BA01: ingest frozen evidence from prepared copies and copy it into every
    # workspace BEFORE worker-runtime records prepared_hashes; freeze in the
    # runner subprocess verifies against those hashes.
    from .evidence.ingest import ingest_snapshot
    from .evidence.workspace_evidence import place_evidence

    # Phase C (C-T10): a selected pack is frozen with the run and injected
    # into every prepared workspace; oracle/ and golden-cases/ never enter.
    if pack_selection is not None:
        from .strategy.taskpacks import inject_pack_into_workspace, pack_worker_files

        pack_dir, pack_doc = pack_selection
        pack_files = pack_worker_files(pack_dir)
        run.manifest["pack"] = {
            "pack_id": pack_doc.get("id"),
            "version": pack_doc.get("version"),
            "pack_hash": pack_doc.get("pack_hash"),
            "source": pack_doc.get("source"),
            "delivery_strategy": pack_doc.get("delivery_strategy"),
            "acceptance": pack_doc.get("acceptance") or {"hash": None, "files": []},
        }
        for workspace in workspaces.values():
            inject_pack_into_workspace(workspace.cwd, pack_files)
        run.save_manifest()
    prepared_roots = [w.cwd / "input" if w.workspace_type == "Document" else w.cwd for w in workspaces.values()]
    snapshot = ingest_snapshot(run.run_dir, prepared_roots)
    for workspace in workspaces.values():
        place_evidence(workspace, snapshot)
    run.manifest["evidence"] = snapshot.snapshot_meta()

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

        run.manifest["quorum"] = determine_quorum(
            0, len(run.manifest["workers"]), strategy=str(run.manifest.get("strategy") or "race")
        )
        _set_run_state(run, "FAILED", reason="no_eligible_workers")
        run.save_manifest()
        run.save_public_status()
        return run.manifest["run_id"]
    config_hash = hashlib.sha256(
        json.dumps(run_config.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    lifecycle.freeze_inputs(
        run,
        task_sha256=run.manifest["task_sha256"],
        evidence_snapshot_hash=snapshot.snapshot_hash,
    )
    lifecycle.assign_slots(run, config_hash=config_hash)
    from .runtime.events import replay as replay_events
    from .storage.catalog import register_run

    first_event_hash = replay_events(run.run_dir / "events.jsonl")[0].event["sha256"]
    register_run(
        root / "runs",
        run.manifest["run_id"],
        create_key=run.manifest["create_key"],
        initial_event_hash=first_event_hash,
        controlled_path=run.manifest["run_id"],
    )
    lifecycle.transition_run(run, "QUEUED", reason="registered")
    runner = subprocess.Popen(
        [sys.executable, "-I", "-X", "utf8", str(Path(__file__).resolve().parents[1] / "arena.py"), "_run", run.manifest["run_id"], "--root", str(root)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    run.manifest["runner"] = {"pid": runner.pid, "start_token": pid_start_token(runner.pid)}
    threading.Thread(target=runner.wait, daemon=True).start()
    lifecycle.transition_run(run, "RUNNING", reason="runner_spawned")
    return run.manifest["run_id"]


def _read_json_view(path: Path, timeout: float = 2.0) -> Any:
    """Read a JSON view written by os.replace() in another process.

    On Windows os.replace() leaves the replaced file delete-pending for a few
    milliseconds; an open() in that window is denied (ERROR_ACCESS_DENIED ->
    PermissionError). POSIX rename() needs no such retry, and a genuinely
    unreadable file still raises once the deadline passes.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)


def load_run(root: str | Path, run_id: str) -> Run:
    root = Path(root)
    # CR-009: run_id is a caller-supplied path segment; a traversal id must
    # never resolve outside the runs root.
    from .storage.catalog import RegistrationError, validate_run_id

    try:
        validate_run_id(run_id)
    except RegistrationError as exc:
        raise RunRecoveryError(str(exc)) from exc
    run_dir = root / "runs" / run_id
    if not run_dir.resolve().is_relative_to((root / "runs").resolve()):
        raise RunRecoveryError(f"run path escapes the runs root: {run_id!r}")
    manifest = _read_json_view(run_dir / "manifest.json")
    slot_to_worker = _read_json_view(run_dir / "progress-map.json")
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


def _refresh_manifest_view(run: Run) -> None:
    """Re-read the manifest VIEW after a liveness probe proved the producer gone.

    Only called from the recovery path, only after `_runner_alive` returned
    False, and only while the view still claims RUNNING/STARTING. With the
    producer dead nothing else writes these files, so this re-read is stable —
    it closes the window where a reader decided on a snapshot taken while the
    runner was still alive and then observed its completed work as a crash.
    The AUTHORITATIVE state is still the event stream; this never derives state
    from the view.
    """
    try:
        fresh = json.loads(run.manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return
    if isinstance(fresh, dict):
        run.manifest = fresh


def status_run(root: str | Path, run_id: str) -> dict[str, Any]:
    run = refresh_run_state(load_run(root, run_id))
    status = run.public_status()
    # R01/R02: surface the AUTHORITATIVE state + current event seq next to the
    # compatibility view so a forged/stale manifest state can never pass as
    # truth and mutation clients can read the version they must write against.
    from .runtime.lifecycle import canonical_state

    status["authoritative_state"] = canonical_state(run)
    try:
        from .runtime.events import replay as replay_events

        status["version"] = max((record.seq for record in replay_events(run.run_dir / "events.jsonl")), default=0)
    except Exception:
        status["version"] = 0
    return status


def wait_run(root: str | Path, run_id: str, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        status = status_run(root, run_id)
        # N2 (round-3 review): the AUTHORITATIVE state ends the wait even when
        # the compatibility view is stale (a producer that appended the
        # terminal event but crashed before saving the manifest must not
        # hang readers forever — the read path only flags, it never heals).
        if status["state"] in TERMINAL_STATES or status.get("authoritative_state") in TERMINAL_STATES:
            return status
        if time.monotonic() >= deadline:
            return status
        time.sleep(0.5)


def cancel_run(root: str | Path, run_id: str) -> dict[str, Any]:
    run = refresh_run_state(load_run(root, run_id))
    # R01 I3: with an event stream the AUTHORITY is the derived state — a forged
    # manifest["state"] can neither fake a terminal (skipping cancel) nor fake
    # "RUNNING". Legacy runs without a stream still fall back to the view.
    from .runtime.lifecycle import canonical_state, has_event_stream

    guard_state = canonical_state(run) if has_event_stream(run) else run.manifest.get("state")
    if guard_state in TERMINAL_STATES:
        return run.public_status()
    from .runtime import lifecycle

    # GA-006: durable cancel intent BEFORE any signal (crash-safe ordering).
    if lifecycle.has_event_stream(run):
        lifecycle.append_run_event(
            run,
            "CANCEL_REQUESTED",
            {"reason": "operator_cancel", "scope": "run"},
            key=f"cancel-requested:{run_id}",
        )
    cleaned = True
    pids_path = run.run_dir / "worker-pids.json"
    try:
        worker_pids = json.loads(pids_path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        worker_pids = {}
    try:
        for entry in worker_pids.values():
            if not cancel_process(int(entry.get("pid", 0)), str(entry.get("start_token", ""))):
                cleaned = False
        runner = run.manifest.get("runner") or {}
        if not cancel_process(int(runner.get("pid", 0)), str(runner.get("start_token", ""))):
            cleaned = False
    except Exception:  # fault-injection or OS error: cleanup is uncertain, never clean
        cleaned = False
    # Uncertain cleanup must never present as a clean CANCELLED run (T05).
    final_state = "CANCELLED" if cleaned else "INTERRUPTED"

    if lifecycle.has_event_stream(run):
        lifecycle.append_run_event(
            run,
            "CANCEL_COMPLETED",
            {"cleanup_verified": cleaned, "final_state": final_state, "scope": "run"},
            key=f"cancel-completed:{run_id}",
        )
        try:
            lifecycle.transition_run(run, final_state, reason="cancel")
        except Exception:
            # Legacy/compat edge: state still lands, but never silently.
            _set_run_state(run, final_state, reason="cancel_compat_unvalidated")
    run.manifest["integrity_events"].append({"type": "CANCEL", "cleanup_verified": cleaned})
    for worker in run.manifest["workers"].values():
        if worker.get("status") not in TERMINAL_STATES:
            worker["status"] = "CANCELLED" if cleaned else "INTERRUPTED"
            worker["eligible"] = False
    run.save_manifest()
    run.save_public_status()
    return run.public_status()


class SlotError(ValueError):
    """Anonymous slot operation rejected (unknown slot, frozen run, active attempt)."""


class RunRecoveryError(ValueError):
    """_run recovery refused: terminal runs/attempts are immutable (GA-003/A9)."""


def _validate_attempt_outcome(from_state: str, status: str) -> None:
    """Canonical attempt machine is the single authority for outcome edges (GA-003).

    Terminal attempts are immutable (A9): a terminal from_state must raise.
    """
    from .runtime import state as state_machine

    target = _ATTEMPT_STATE_BY_STATUS.get(status)
    if target is None:
        return
    state_machine.validate_attempt_transition(from_state, target)


def _stale_attempts(run: Run) -> list[tuple[str, dict, str]]:
    """Current-attempt leases that are stale or identity-mismatched (GA-007/R14)."""
    from .process import pid_start_token
    from .runtime import lease as lease_module

    attempts_dir = run.run_dir / "attempts"
    if not attempts_dir.is_dir():
        return []
    now = time.time()
    threshold = lease_module.HEARTBEAT_INTERVAL_SECONDS * lease_module.STALE_MULTIPLIER
    workers = run.manifest.get("workers", {})
    stale: list[tuple[str, dict, str]] = []
    for entry in sorted(attempts_dir.iterdir()):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        record = lease_module.read_lease(entry)
        if record is None:
            continue
        worker_id = str(record.get("worker_id") or "")
        worker = workers.get(worker_id)
        if worker is None:
            continue
        if worker.get("status") not in {"PENDING", "STARTING", "RUNNING"}:
            continue  # terminal attempt: a stopped lease is expected, never stale-recovered
        current = worker.get("current_attempt_id")
        if current and current != entry.name:
            continue  # preserved older attempt: its stopped lease is expected
        pid = int(record.get("pid", 0) or 0)
        token = str(record.get("start_token", "") or "")
        live_token = pid_start_token(pid) if pid > 0 else ""
        alive = bool(live_token)
        identity = bool(token) and live_token == token
        klass = lease_module.classify_lease(
            record,
            now=now,
            stale_after=threshold,
            process_alive=alive,
            identity_matches=identity,
        )
        if klass in {"stale_live_pid", "stale_dead_pid", "identity_mismatch"}:
            stale.append((worker_id, record, klass))
    return stale


def _recover_stale_attempts(run: Run) -> None:
    """Conservatively mark stale attempts INTERRUPTED; never resend intents (GA-007)."""
    stale = _stale_attempts(run)
    if not stale:
        return
    from .runtime import lifecycle

    lifecycle_ok = lifecycle.has_event_stream(run)
    for worker_id, record, klass in stale:
        worker = run.manifest["workers"].get(worker_id, {})
        worker["status"] = "INTERRUPTED"
        worker["cleanup_verified"] = False
        worker["eligible"] = False
        if lifecycle_ok:
            lifecycle.append_run_event(
                run,
                "ATTEMPT_INTERRUPTED",
                {
                    "attempt_id": record.get("attempt_id"),
                    "cleanup_verified": False,
                    "reason": f"lease_{klass}",
                    "no_auto_resend": True,
                },
                key=f"attempt-interrupted:{record.get('attempt_id')}",
                attempt_id=str(record.get("attempt_id") or ""),
            )
    run.manifest["integrity_events"].append(
        {
            "type": "LOST_HEARTBEAT",
            "detail": "stale attempt lease; conservative INTERRUPTED (cleanup_verified=false)",
        }
    )
    if lifecycle_ok:
        try:
            lifecycle.transition_run(run, "INTERRUPTED", reason="lease_stale")
        except Exception:
            # Legacy/compat edge: state still lands, but never silently.
            _set_run_state(run, "INTERRUPTED", reason="lease_stale_compat_unvalidated")
    run.save_manifest()
    run.save_public_status()


def refresh_run_state(run: Run) -> Run:
    # R01: the event stream is authoritative; the manifest is a view. The read
    # path must NEVER rewrite live state (that flaps runs driven by writers that
    # pre-date full event coverage — see _set_run_state); it flags divergence
    # once per distinct mismatch so operators can reconcile, and surfaces the
    # authoritative state to callers via status_run.
    from .runtime.lifecycle import canonical_state

    derived = canonical_state(run)
    manifest_run_state = run.manifest.get("run_state")
    if derived != manifest_run_state:
        # CRITICAL (R01): the read path never rewrites the STATE VIEW. A
        # read-modify-write here races the producing runner and can overwrite
        # its newer state with this reader's stale snapshot (observed: a live
        # run regressed JUDGING -> RESULTS_FROZEN and stalled). The divergence
        # is surfaced to callers (status_run.authoritative_state) and recorded
        # on the APPEND-ONLY stream only. Recovery below still runs: it only
        # writes when the RUNNER IS GONE or an attempt lease is stale, both of
        # which are observable facts a reader owns.
        detail = f"manifest={manifest_run_state} authoritative={derived}"
        from .runtime import lifecycle
        from .runtime.events import IdempotencyConflict, append as append_event

        if lifecycle.has_event_stream(run):
            try:
                append_event(
                    run.run_dir / "events.jsonl",
                    "MANIFEST_STATE_MISMATCH",
                    {"detail": detail},
                    idempotency_key=f"manifest-mismatch:{run.manifest['run_id']}:{manifest_run_state}->{derived}",
                    run_id=run.manifest["run_id"],
                    visibility="private",
                )
            except IdempotencyConflict:
                pass
    if derived in TERMINAL_STATES:
        # N3 (round-3 review): recovery gates on the DERIVED state — a run
        # whose authoritative state is terminal (producer finished; the view
        # only lags) must never be flipped to INTERRUPTED, which would also
        # rewrite load_catalog_facts business_complete.
        return run
    if _runner_alive(run):
        if run.manifest.get("state") in {"RUNNING", "STARTING"}:
            _recover_stale_attempts(run)
        return run
    # F-R05b (V3 e2e, real race): probe liveness BEFORE deciding, then decide on
    # the post-probe snapshot. Reading the view first and probing second let a
    # reader holding a stale manifest (state=RUNNING) observe a producer that had
    # already finished the whole run (packet built, view=AWAITING_JUDGE) and
    # exited — then commit JUDGING -> INTERRUPTED, a legal edge that permanently
    # killed a healthy, fully-produced run. With the producer gone nothing else
    # writes, so this re-derivation is stable.
    #
    # P2-5 (independent review): the gate must NOT be the manifest VIEW. The
    # view can legitimately read RESULTS_FROZEN (written directly by
    # finalize_results outside the state machine); gating on it left a run whose
    # producer died in that window permanently stuck (unreadable by `_run`,
    # which refuses anything but QUEUED/RUNNING). The runner RECORD is the right
    # signal: its presence means a producer was started (so "no live pid" means
    # "died", not "never started" — the QUEUED window has no record at all).
    runner_record = run.manifest.get("runner") or {}
    _refresh_manifest_view(run)
    settled = canonical_state(run)
    if settled in TERMINAL_STATES:
        return run
    if run.manifest.get("state") in TERMINAL_STATES:
        # OPERATOR-FACING compat states live only in the view: AWAITING_JUDGE and
        # AWAITING_INTEGRATION are not valid edges of the run machine, so the
        # derived state legitimately stays VERIFYING while the run waits on a
        # human. A dead producer there delivered its output — interrupting it
        # would destroy the operator capability the run exists to hand over
        # (this is exactly how a team run at the integration gate was being
        # flipped to INTERRUPTED).
        return run
    if not _producer_orphaned(settled, run):
        return run
    if not (runner_record.get("pid") and runner_record.get("start_token")):
        # No producer was ever recorded for this run: nothing to orphan.
        return run
    _set_run_state(run, "INTERRUPTED", reason="runner_process_is_no_longer_alive")
    return run


def _producer_orphaned(settled: str, run: Run) -> bool:
    """True when a dead runner left real work unfinished.

    Only in-flight producer states can be orphaned. JUDGING is normally
    operator-facing (the packet was built, the run awaits a human), but a
    runner that died DURING the Standard review also sits in JUDGING with no
    review record at all — that run cannot progress on its own, so it is
    orphaned too (P2-6).

    The JUDGING gate only applies to strategies that RUN a review stage
    (``review_required``). For direct/race/hybrid there is no review record by
    design, so "no report.json" says nothing about whether the producer
    finished — treating it as a crash would convert every healthy produced
    run into INTERRUPTED.
    """
    if settled in _ORPHANABLE_STATES:
        return True
    if settled == "JUDGING":
        from .review.evidence import review_required

        if not review_required(str(run.manifest.get("strategy") or "race")):
            return False
        return not _review_recorded(run)
    return False


def _review_recorded(run: Run) -> bool:
    """True when the review stage wrote its report record (any verdict).

    Existence of a parseable ``review/report.json`` proves the review stage ran
    to its end. It does NOT mean the review passed — ``completed: false`` is a
    legitimate delivered outcome (no evaluator configured, uncovered claims),
    and treating it as a crash would mislabel a finished run as INTERRUPTED.

    F14: for a Deep run the Standard record is written BEFORE the Deep chain
    starts, so its presence says nothing about whether Deep finished. A runner
    that died mid-Deep therefore left a zombie in JUDGING that the orphan probe
    considered healthy — it would sit there forever, unfreezable (freeze refuses
    an incomplete Deep) and un-interruptible. A Deep run counts as recorded only
    once the manifest carries the Deep outcome, which is written after the chain
    returns (or records its honest INCOMPLETE).
    """
    try:
        report = json.loads((run.run_dir / "review" / "report.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    if not isinstance(report, dict):
        return False
    if run.manifest.get("review_depth") == "Deep":
        deep = (run.manifest.get("review") or {}).get("deep")
        return isinstance(deep, dict) and "completed" in deep
    return True



RESOLVED_ARBITRATION_STATUSES = frozenset({"accepted", "rejected", "amended"})


def _count_resolved_arbitrations(arbitration_dir) -> int:
    """Resolved-verdict count for the manifest summary.

    Round-4 review: an unreadable arbitration file used to raise out of the
    finalization path (turning the run into JUDGE_PACKET_FAILED instead of an
    honest incomplete review). Unreadable files are counted as NOT resolved —
    the summary never claims a verdict it could not read.
    """
    from pathlib import Path as _Path

    directory = _Path(arbitration_dir)
    if not directory.is_dir():
        return 0
    resolved = 0
    for path in directory.glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            # Every unreadable-artifact class, named explicitly:
            #  OSError             - I/O failure
            #  ValueError          - json.JSONDecodeError, UnicodeDecodeError and
            #                        the plain ValueError from CPython's
            #                        integer-string limit (>=4300 digit literal)
            #  RecursionError      - deeply nested JSON (RuntimeError subclass,
            #                        NOT a ValueError: must be named)
            # None of them may abort finalization.
            continue
        # Valid JSON that is not an OBJECT ([] / null / "x" / 3) carries no
        # verdict — counted as not resolved, never an AttributeError out of the
        # finalization path.
        if not isinstance(record, dict):
            continue
        # Only the explicit decided verdicts count; anything else ("bogus", 123,
        # [] / {} , missing) is not a resolution this summary may claim. The
        # isinstance guard matters: membership on a frozenset raises TypeError
        # for unhashable values, so a list/dict resolution must not reach it.
        resolution = record.get("resolution")
        if isinstance(resolution, str) and resolution in RESOLVED_ARBITRATION_STATUSES:
            resolved += 1
    return resolved


def _reset_attempt_model_evidence(worker: dict) -> None:
    """A new attempt starts with fresh attempt-scoped evidence (GA-005/T04)."""
    worker["model"] = None
    worker["provider"] = None
    worker["effort"] = None
    worker["final_message"] = ""
    worker["usage"] = None
    evidence = worker.setdefault("model_evidence", {})
    evidence["observed"] = {"model": None, "provider": None, "reason": "not_yet_observed"}


def _apply_attempt_model_evidence(worker: dict, envelope, attempt_root: Path) -> None:
    """Record observed evidence for the CURRENT attempt only; never inherit (GA-005)."""
    evidence = worker.setdefault("model_evidence", {})
    if envelope is not None:
        worker["model"] = getattr(envelope, "model", None)
        worker["provider"] = getattr(envelope, "provider", None)
        worker["effort"] = None
        worker["usage"] = getattr(envelope, "usage", None)
        worker["final_message"] = getattr(envelope, "final_message", "")
        observed = {
            "model": worker["model"],
            "provider": worker["provider"],
            "effort": None,
            "reported_effort": getattr(envelope, "effort", None),
        }
        if observed["model"] is None:
            observed["reason"] = "cli_envelope_not_exposed"
        else:
            observed["source"] = "cli_envelope"
        observed["reason"] = "cli_envelope_not_exposed" if observed["model"] is None else "observed_effort_unknown"
    else:
        _reset_attempt_model_evidence(worker)
        worker["effort"] = None
        observed = {"model": None, "provider": None, "effort": None, "reason": "cli_envelope_not_exposed"}
    evidence["observed"] = observed
    from .runtime.model_evidence import verify_model_evidence

    evidence["verification"] = verify_model_evidence(
        evidence.get("requested") or {},
        observed,
        downgraded=bool(worker.get("downgraded")),
    )
    attempt_root.mkdir(parents=True, exist_ok=True)
    _atomic_json(
        attempt_root / "model-evidence.json",
        {
            "requested": evidence.get("requested"),
            "configured": evidence.get("configured"),
            "observed": observed,
            "verification": evidence.get("verification"),
        },
    )


def _record_attempt_usage(run: Run, result, attempt_id: str) -> None:
    """Record one worker attempt without turning unknown usage into zero."""
    from .runtime.usage import record_usage
    import shutil

    attempt_root = run.run_dir / "attempts" / attempt_id
    try:
        attempt_root.mkdir(parents=True, exist_ok=True)
        for log_kind, target_name in (("stdout", "stdout.raw"), ("stderr", "stderr.log")):
            source = (getattr(result, "log_paths", None) or {}).get(log_kind)
            target = attempt_root / target_name
            if source and Path(source).is_file() and not target.exists():
                shutil.copyfile(source, target)
    except OSError as exc:
        run.manifest["workers"][result.worker_id]["usage_warning"] = f"attempt log preservation failed: {exc}"

    envelope = result.envelope
    usage = getattr(envelope, "usage", None) if envelope is not None else None
    usage = usage if isinstance(usage, dict) else {}
    def numeric(value):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or not math.isfinite(value):
            return None
        return value

    input_tokens = numeric(usage.get("input", usage.get("prompt_tokens")))
    output_tokens = numeric(usage.get("output", usage.get("completion_tokens")))
    total_tokens = numeric(usage.get("totalTokens", usage.get("total_tokens")))
    if total_tokens is None and input_tokens is not None and output_tokens is not None:
        total_tokens = input_tokens + output_tokens
    cost = usage.get("cost") if isinstance(usage.get("cost"), dict) else {}
    cost_estimate = numeric(cost.get("total"))
    worker = run.manifest["workers"][result.worker_id]
    from .runtime.magpie_usage import correlate_magpie_usage

    session_id = getattr(envelope, "session_id", None)
    try:
        correlation = correlate_magpie_usage(
            session_id,
            started_at=getattr(result, "started_at", None),
            finished_at=getattr(result, "finished_at", None),
        )
    except Exception as exc:
        correlation = {"status": "unknown", "reason": f"correlation_error: {exc}", "request_count": 0}
    if correlation["status"] == "matched":
        evidence = worker.setdefault("model_evidence", {})
        observed = evidence.setdefault("observed", {})
        complete = (
            correlation.get("efforts_complete") is True
            and correlation.get("models_complete") is True
        )
        served_efforts = correlation.get("served_efforts") or []
        served_models = correlation.get("models") or []
        unique_effort = (
            correlation.get("efforts_complete") is True
            and len(served_efforts) == 1
        )
        unique_model = (
            correlation.get("models_complete") is True
            and len(served_models) == 1
        )
        observed["effort"] = served_efforts[0] if unique_effort else None
        observed["model"] = served_models[0] if unique_model else None
        observed["source"] = "magpie_usage_log"
        if unique_effort and unique_model:
            observed.pop("reason", None)
        elif not complete:
            observed["reason"] = "magpie_usage_incomplete"
        else:
            observed["reason"] = "magpie_usage_ambiguous"
        from .runtime.model_evidence import verify_model_evidence

        evidence["verification"] = verify_model_evidence(
            evidence.get("requested") or {},
            observed,
            downgraded=bool(worker.get("downgraded")),
        )
        _atomic_json(
            attempt_root / "model-evidence.json",
            {
                "requested": evidence.get("requested"),
                "configured": evidence.get("configured"),
                "observed": observed,
                "verification": evidence["verification"],
                "magpie_correlation": correlation,
            },
        )
    try:
        json.dumps(usage, allow_nan=False)
        raw_usage = usage or None
    except (TypeError, ValueError):
        raw_usage = None
    try:
        record_usage(
            run.run_dir,
            run_id=run.manifest["run_id"],
            strategy=str(run.manifest.get("strategy") or "race"),
            scope="worker_attempt",
            attempt_id=attempt_id,
            api_requests=None,
            cli_invocations=1,
            tokens_actual=total_tokens,
            tokens_status="actual" if total_tokens is not None else "unknown",
            cost_actual_usd=None,
            cost_estimate_usd=cost_estimate,
            cost_status="estimated" if cost_estimate is not None else "unknown",
            duration_seconds=result.elapsed_seconds,
            concurrency=result.observed_concurrency,
            extra={
                "worker_id": result.worker_id,
                "status": result.status,
                "reason": result.reason,
                "requested": (worker.get("model_evidence") or {}).get("requested"),
                "observed": (worker.get("model_evidence") or {}).get("observed"),
                "request_id": getattr(envelope, "request_id", None),
                "session_id": session_id,
                "magpie_correlation": correlation,
                "raw_usage": raw_usage,
            },
        )
    except Exception as exc:
        worker["usage_warning"] = f"attempt usage recording failed: {exc}"


def _heartbeat_loop(run: Run, attempt_ids: dict[str, str], pid_file: Path, interval: int, stop_event: threading.Event) -> None:
    """Rewrite per-attempt leases every interval while attempts run (GA-007)."""
    from .runtime import lease as lease_module

    while not stop_event.wait(interval):
        try:
            entries = json.loads(Path(pid_file).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            continue
        for worker_id, entry in entries.items():
            attempt_id = attempt_ids.get(worker_id)
            if not attempt_id:
                continue
            try:
                lease_module.write_lease(
                    run.run_dir / "attempts" / attempt_id,
                    run_id=run.manifest["run_id"],
                    worker_id=worker_id,
                    attempt_id=attempt_id,
                    pid=int(entry.get("pid", 0)),
                    start_token=str(entry.get("start_token", "")),
                )
            except (OSError, ValueError):
                continue


def _start_heartbeat(run: Run, attempt_ids: dict[str, str], pid_file: Path, interval: int) -> tuple[threading.Event, threading.Thread]:
    stop_event = threading.Event()
    thread = threading.Thread(
        target=_heartbeat_loop,
        args=(run, attempt_ids, Path(pid_file), int(interval), stop_event),
        daemon=True,
        name="arena-heartbeat",
    )
    thread.start()
    return stop_event, thread


def _slot_worker(run: Run, slot: str) -> str:
    if slot not in run.slot_to_worker:
        raise SlotError(f"unknown anonymous slot: {slot}")
    return run.slot_to_worker[slot]


def _verdict_frozen(run: Run) -> bool:
    return (run.run_dir / "judge" / "freeze.json").exists()


def _slot_view(run: Run, slot: str) -> dict[str, Any]:
    worker_id = _slot_worker(run, slot)
    worker = run.manifest["workers"].get(worker_id, {})
    return {
        "run_id": run.manifest["run_id"],
        "slot": slot,
        "state": worker.get("status", "PENDING"),
        "cleanup_verified": worker.get("cleanup_verified"),
        "run_state": run.manifest.get("run_state"),
    }


def cancel_slot(root: str | Path, run_id: str, slot: str) -> dict[str, Any]:
    """Cancel exactly one slot; other slots keep running (T18). Idempotent."""
    run = refresh_run_state(load_run(root, run_id))
    worker_id = _slot_worker(run, slot)
    if _verdict_frozen(run):
        raise SlotError("run verdict is frozen; slot cancel refused")
    worker = run.manifest["workers"][worker_id]
    if worker.get("status") in TERMINAL_STATES:
        return _slot_view(run, slot)  # already terminal: idempotent no-op
    if run.manifest.get("state") in TERMINAL_STATES:
        raise SlotError("run is already terminal")
    try:
        entries = json.loads((run.run_dir / "worker-pids.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        entries = {}
    entry = entries.get(worker_id)
    from .runtime import lifecycle

    attempt_id = worker.get("current_attempt_id") or f"{run.manifest['run_id']}-{worker_id}-1"
    # GA-006: slot cancel intent is durable before any signal.
    if lifecycle.has_event_stream(run):
        lifecycle.append_run_event(
            run,
            "CANCEL_REQUESTED",
            {"reason": "slot_cancel", "scope": "slot", "slot": slot, "attempt_id": attempt_id},
            key=f"cancel-requested:{attempt_id}",
            slot=slot,
            attempt_id=attempt_id,
        )
    if worker.get("status") == "PENDING" and not entry:
        # CR-026: a PENDING slot never spawned a process — there is nothing to
        # clean, so the cancel is trivially verified. Falling through to
        # cleaned=False produced INTERRUPTED, and PENDING->INTERRUPTED is not
        # a legal attempt edge, so every pending-slot cancel raised StateError.
        cleaned = True
    else:
        try:
            cleaned = (
                cancel_process(int(entry.get("pid", 0)), str(entry.get("start_token", "")))
                if entry
                else False  # unknown cleanup is never eligible
            )
        except Exception:  # fault-injection or OS error: cleanup uncertain
            cleaned = False
    _validate_attempt_outcome(
        worker.get("status") or "RUNNING", "CANCELLED" if cleaned else "INTERRUPTED"
    )
    worker.update({"status": "CANCELLED" if cleaned else "INTERRUPTED", "cleanup_verified": cleaned, "eligible": False})

    if lifecycle.has_event_stream(run):
        lifecycle.append_run_event(
            run,
            "ATTEMPT_CANCELLED",
            {"attempt_id": attempt_id, "cleanup_verified": cleaned, "reason": "slot_cancel"},
            key=f"slot-cancel:{attempt_id}",
            slot=slot,
            attempt_id=attempt_id,
        )
    run.save_manifest()
    run.save_public_status()
    return _slot_view(run, slot)


def _normalized_failure_reason(value: Any) -> str | None:
    text = str(value or "").lower()
    for code in ("reasoning_timeout", "reasoning_token_cap", "reasoning_budget_cap"):
        if re.search(rf"(?<![a-z_]){code}(?![a-z_])", text):
            return code
    return None


def _discard_replay_workspaces(attempt_root: Path, workspaces: dict | None, workspace_type: str) -> None:
    """CR-015: remove a refused/failed replay's freshly created workspaces.

    Without this the abandoned workspace root (Document temp copy or Build
    git worktree) and the empty attempt archive leak on disk for every
    baseline-mismatch or setup failure. Prepared workspaces hold read-only
    files/directories (TASK.md, input/, pack/, evidence/), so permissions are
    relaxed before removal instead of silently skipping them.
    """
    import shutil

    def _force_remove(path: Path) -> None:
        try:
            if not path.exists():
                return
            for current_root, dir_names, file_names in os.walk(path):
                for name in dir_names:
                    try:
                        (Path(current_root) / name).chmod(0o755)
                    except OSError:
                        pass
                for name in file_names:
                    try:
                        (Path(current_root) / name).chmod(0o644)
                    except OSError:
                        pass
            shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass

    seen_roots: set[Path] = set()
    for workspace in (workspaces or {}).values():
        cwd = Path(workspace.cwd)
        if workspace_type == "Build":
            try:
                from .workspaces import _git

                source_root = Path(workspace.source_root)
                _git(source_root, "worktree", "remove", "--force", str(cwd), check=False)
                _git(source_root, "worktree", "prune", check=False)
            except Exception:
                pass  # the directory removal below still bounds the leak
        workspace_root = cwd.parent
        try:
            resolved_root = workspace_root.resolve()
            if (
                workspace_root.exists()
                and resolved_root != Path(attempt_root).resolve()
                and resolved_root not in seen_roots
            ):
                seen_roots.add(resolved_root)
                _force_remove(workspace_root)
        except OSError:
            pass
    _force_remove(attempt_root)


def _inject_frozen_pack(run, root: Path, workspace, original_cwd: Path | None) -> None:
    """CR-015: restore the frozen worker-visible pack into a replay workspace.

    start_run injected ``pack/`` into every prepared workspace AFTER prepare
    and BEFORE the worker launched; a replay that skipped this ran on
    different inputs than the frozen run. Fail-closed: when neither the pack
    registry nor the original workspace can supply the files, the replay is
    refused instead of silently running unpacked.
    """
    pack_meta = run.manifest.get("pack")
    if not isinstance(pack_meta, dict) or not pack_meta.get("pack_id"):
        return
    pack_ref = str(pack_meta["pack_id"])
    if pack_meta.get("version"):
        pack_ref = f"{pack_ref}@{pack_meta['version']}"
    try:
        from .strategy.taskpacks import inject_pack_into_workspace, pack_worker_files, resolve_pack

        pack_dir, _doc = resolve_pack(Path(root), pack_ref)
        inject_pack_into_workspace(workspace.cwd, pack_worker_files(pack_dir))
        return
    except Exception:
        pass
    import shutil

    original_pack = Path(original_cwd or Path()) / "pack"
    if original_cwd and original_pack.is_dir():
        target = Path(workspace.cwd) / "pack"
        try:
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(original_pack, target)
            return
        except OSError:
            pass
    raise SlotError(
        f"frozen task pack {pack_ref!r} could not be restored for the replay workspace"
    )


def _place_frozen_evidence(run, workspace) -> None:
    """CR-015: re-place the frozen evidence snapshot into a replay workspace.

    Mirrors start_run: evidence/ + EVIDENCE.md land in the workspace and the
    Document prepared hashes are refreshed so the freeze still verifies.
    """
    evidence_meta = run.manifest.get("evidence")
    evidence_dir = run.run_dir / "evidence"
    if not isinstance(evidence_meta, dict):
        return
    if not (evidence_dir / "manifest-summary.json").is_file():
        return
    from .evidence.ingest import EvidenceSnapshot
    from .evidence.workspace_evidence import place_evidence

    snapshot = EvidenceSnapshot(
        run_dir=run.run_dir,
        input_snapshot_id=str(evidence_meta.get("input_snapshot_id") or ""),
        snapshot_hash=str(evidence_meta.get("snapshot_hash") or ""),
        extractor_version=str(evidence_meta.get("extractor_version") or ""),
        manifest={},
        anchors={},
        summary_path=evidence_dir / "manifest-summary.json",
        anchors_path=evidence_dir / "anchors.json",
        view_dir=evidence_dir / "view",
    )
    place_evidence(workspace, snapshot)


def replay_slot(
    root: str | Path,
    run_id: str,
    slot: str,
    *,
    effort_override: str | None = None,
    downgrade_context: dict | None = None,
    finalize: bool = True,
) -> dict[str, Any]:
    """Re-run one slot as a NEW attempt on the same baseline (T17).

    Original attempt artifacts are preserved under attempts/<attempt_id>; the
    current candidate view is replaced only for this slot. Refused after
    verdict freeze or when the input/source baseline changed.
    """
    root = Path(root).resolve()
    run = load_run(root, run_id)
    worker_id = _slot_worker(run, slot)
    if _verdict_frozen(run):
        raise SlotError("run verdict is frozen; replay refused")
    # R01: derived state is the authority when an event stream exists.
    from .runtime.lifecycle import canonical_state, has_event_stream as _has_stream

    canonical = canonical_state(run) if _has_stream(run) else run.manifest.get("run_state")
    if canonical not in {"RUNNING"}:
        raise SlotError(f"run state {canonical} is not replayable (replay refused after CANDIDATES_FROZEN)")
    worker = run.manifest["workers"][worker_id]
    if worker.get("status") in {"PENDING", "STARTING", "RUNNING"}:
        raise SlotError("slot has an active attempt; cancel it before replay")
    retry_of = worker.get("current_attempt_id")
    from .runtime import lifecycle
    from .runtime.events import replay as replay_events

    events = replay_events(run.run_dir / "events.jsonl") if lifecycle.has_event_stream(run) else []
    previous_worker_snapshot = copy.deepcopy(worker)
    if downgrade_context:
        from .strategy.effort_policy import plan_effort_downgrade
        from .runtime.model_evidence import models_match

        frozen_config = config_from_dict(run.manifest["config"])
        policy = frozen_config.effort_downgrade
        if policy.get("mode") != "business" or policy.get("authorized") is not True:
            raise SlotError("effort downgrade requires authorized business mode")
        if policy.get("max_auto_downgrades", 0) < 1:
            raise SlotError("automatic effort downgrade is disabled by policy")
        authorization_ref = downgrade_context.get("authorization_ref")
        if not authorization_ref or authorization_ref != policy.get("authorization_ref"):
            raise SlotError("downgrade authorization reference is missing or mismatched")
        reason_code = downgrade_context.get("reason_code")
        if reason_code not in policy.get("allowed_reason_codes", []):
            raise SlotError("failure reason is not allowed by the downgrade policy")
        finished_attempt_ids = {
            record.payload.get("attempt_id"): record.payload.get("reason")
            for record in events
            if record.event["kind"] == "WORKER_FINISHED"
        }
        if worker.get("cleanup_verified") is not True:
            raise SlotError("effort downgrade requires verified worker cleanup")
        if retry_of not in finished_attempt_ids:
            raise SlotError("effort downgrade requires terminal WORKER_FINISHED evidence")
        prior = sum(
            1
            for record in events
            if record.event["kind"] == "REPLAY_REQUESTED"
            and record.payload.get("slot") == slot
            and record.payload.get("to_effort")
            and record.payload.get("attempt_id") in finished_attempt_ids
        )
        evidence = downgrade_context.get("evidence")
        if isinstance(evidence, str):
            try:
                evidence = json.loads(evidence)
            except json.JSONDecodeError:
                evidence = None
        if not isinstance(evidence, dict) or evidence.get("attempt_id") != retry_of:
            raise SlotError("downgrade evidence must bind the failed attempt_id")
        if evidence.get("reason_code") != reason_code:
            raise SlotError("downgrade evidence reason_code does not match policy request")
        if worker.get("status") not in {"FAILED", "TIMEOUT"}:
            raise SlotError("only a failed or timed-out attempt may be downgraded")
        if _normalized_failure_reason(worker.get("reason")) != reason_code:
            raise SlotError("failure reason is not confirmed by the structured worker result")
        log_ref = evidence.get("log_ref")
        log_excerpt = evidence.get("log_excerpt")
        if log_ref not in {"stdout.raw", "stderr.log"}:
            raise SlotError("downgrade evidence log_ref must be stdout.raw or stderr.log")
        if not isinstance(log_excerpt, str) or len(log_excerpt.strip()) < 8 or reason_code not in log_excerpt:
            raise SlotError("downgrade evidence must include log_ref and log_excerpt")
        attempt_dir = (run.run_dir / "attempts" / retry_of).resolve()
        log_path = (attempt_dir / log_ref).resolve()
        if attempt_dir not in log_path.parents or not log_path.is_file():
            raise SlotError("downgrade evidence log_ref is outside the failed attempt")
        if log_excerpt not in log_path.read_text(encoding="utf-8", errors="replace"):
            raise SlotError("downgrade evidence log_excerpt was not found in the failed attempt log")
        try:
            attempt_evidence = json.loads((attempt_dir / "model-evidence.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise SlotError("failed attempt model evidence is missing or unreadable")
        correlation = attempt_evidence.get("magpie_correlation") if isinstance(attempt_evidence, dict) else None
        previous_observed = attempt_evidence.get("observed") if isinstance(attempt_evidence, dict) else None
        # CR-030: the effective model the adapter would launch (agent override
        # -> policy override), not the raw agent config field.
        effective_model = _adapter(worker_id).selected_model(frozen_config)
        if (
            not isinstance(correlation, dict)
            or correlation.get("status") != "matched"
            or correlation.get("efforts_complete") is not True
            or correlation.get("models_complete") is not True
            or correlation.get("served_efforts") != ["high"]
            or not isinstance(correlation.get("models"), list)
            or len(correlation.get("models", [])) != 1
            or not models_match(effective_model, correlation["models"][0])
            or not isinstance(previous_observed, dict)
            or previous_observed.get("source") != "magpie_usage_log"
            or previous_observed.get("effort") != "high"
            or not models_match(effective_model, previous_observed.get("model"))
        ):
            raise SlotError("failed attempt actual high effort/model is not proven by Magpie evidence")
        current_effort = previous_observed["effort"]
        planned_from_effort = current_effort
        plan = plan_effort_downgrade(
            effective_model or "",
            current_effort or "",
            reason_code or "",
            evidence,
            prior,
            True,
            True,  # the existing pre-launch reservation remains the budget authority
        )
        if plan["status"] != "planned":
            raise SlotError(f"effort downgrade refused: {plan['reason']}")
        if plan["to_effort"] != effort_override:
            raise SlotError("effort override does not match the next supported tier")
        planned_from_effort = plan["from_effort"]
    elif effort_override:
        raise SlotError("effort override requires an authorized downgrade context")
    previous_attempts = [
        record.payload.get("attempt_no", 1)
        for record in events
        if record.event["kind"] == "ATTEMPT_CREATED" and record.payload.get("slot") == slot
    ]
    attempt_no = (max(previous_attempts) if previous_attempts else 0) + 1
    attempt_id = f"{run.manifest['run_id']}-{worker_id}-{attempt_no}"
    config = config_from_dict(run.manifest["config"])
    base_effort = config.agents[worker_id].effort
    if effort_override:
        config.agents[worker_id].effort = effort_override
    runtime = json.loads((run.run_dir / "worker-runtime.json").read_text(encoding="utf-8"))
    item = next((entry for entry in runtime["workers"] if entry["worker_id"] == worker_id), None)
    if item is None:
        raise SlotError("worker runtime record missing")
    task_text = (run.run_dir / "task.md").read_text(encoding="utf-8")
    attempt_root = run.run_dir / "attempts" / attempt_id
    workspace_type = run.manifest["workspace_type"]
    # CR-015: prepare exactly ONE workspace — the full multi-agent config made
    # prepare_*_workspaces create one workspace (or git worktree) per enabled
    # agent and leak every unused one under the attempt directory.
    replay_config = copy.deepcopy(config)
    for name, agent in replay_config.agents.items():
        agent.enabled = (name == worker_id)
    # CR-015: honor the dirty-Build authorization the original run froze.
    allow_dirty = bool(run.manifest.get("allow_dirty"))
    if workspace_type != "Document":
        recorded_manifest = run.manifest.get("input_manifest")
        if isinstance(recorded_manifest, dict) and recorded_manifest.get("clean") is False:
            allow_dirty = True
    workspaces: dict = {}
    try:
        if workspace_type == "Document":
            workspaces = prepare_document_workspaces(attempt_root, Path(run.manifest["source_root"]), replay_config, task_text)
            baseline_ok = workspaces[worker_id].source_snapshot == run.manifest.get("input_manifest")
        else:
            workspaces = prepare_build_workspaces(attempt_root, Path(run.manifest["source_root"]), replay_config, task_text, allow_dirty=allow_dirty)
            baseline_ok = workspaces[worker_id].source_head == item.get("source_head")
        if not baseline_ok:
            raise SlotError("task/input baseline changed; replay refused")
        workspace = workspaces[worker_id]
        # CR-015: the replay must run on the SAME prepared inputs as the
        # original attempt — frozen pack/ and evidence/ are re-injected here,
        # and Document prepared hashes are refreshed by evidence placement.
        _inject_frozen_pack(run, root, workspace, item.get("cwd"))
        _place_frozen_evidence(run, workspace)
    except BaseException:
        # CR-015: a refused or failed replay must not leak the freshly created
        # workspace/worktree or the empty attempt archive.
        _discard_replay_workspaces(attempt_root, workspaces, workspace_type)
        raise
    adapter = _adapter(worker_id)
    # F-R05a: a replay is a NEW real CLI launch and must reserve its own
    # CLI/logical quota before Popen, exactly like the initial launch.
    from .strategy.budget import strategy_ledger

    retry_ledger = strategy_ledger(
        str(run.manifest.get("strategy") or "race"), config,
        ledger_path=run.run_dir / "budget-ledger.json",
        run_stream=run.run_dir / "events.jsonl",
        plan_metadata={
            "run_id": run.manifest["run_id"],
            "strategy": str(run.manifest.get("strategy") or "race"),
        },
    )
    retry_tickets: dict[str, Any] = {}
    spec_argv = adapter.build_argv(workspace.cwd, config, run.manifest["workspace_type"])
    spec = WorkerSpec(
        worker_id=worker_id,
        cwd=workspace.cwd,
        argv=spec_argv,
        env=adapter.build_env(workspace.cwd, config),
        timeout=config.timeouts.agent,
        adapter=adapter,
        log_dir=workspace.archive_dir,
        pid_file=run.run_dir / f"replay-{attempt_no}-pids.json",
        log_limit_bytes=config.log_limit_bytes,
        log_tail_bytes=config.log_tail_bytes,
        on_launch=_worker_spawn_reservation(
            run,
            retry_ledger,
            attempt_id=attempt_id,
            worker_id=worker_id,
            request={
                "argv": spec_argv,
                "task_sha256": run.manifest["task_sha256"],
                "workspace_type": run.manifest["workspace_type"],
                "replay_attempt": attempt_no,
            },
            tickets=retry_tickets,
            lock=threading.Lock(),
        ),
    )
    config_hash = hashlib.sha256(
        json.dumps(config.to_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if retry_of:
        # Preserve the previous attempt's evidence snapshot before it is replaced.
        previous_evidence = run.run_dir / "attempts" / retry_of / "model-evidence.json"
        if not previous_evidence.exists():
            evidence = worker.get("model_evidence") or {}
            observed = evidence.get("observed") or {
                "model": worker.get("model"),
                "provider": worker.get("provider"),
            }
            previous_evidence.parent.mkdir(parents=True, exist_ok=True)
            _atomic_json(
                previous_evidence,
                {
                    "requested": evidence.get("requested"),
                    "configured": evidence.get("configured"),
                    "observed": observed,
                },
            )
    if downgrade_context:
        worker["downgraded"] = True
        adapter = _adapter(worker_id)
        evidence = worker.setdefault("model_evidence", {})
        evidence["requested"] = {
            "model": adapter.selected_model(config),
            "effort": adapter.selected_effort(config),
            "source": "downgrade_policy",
            "base_effort": (evidence.get("requested") or {}).get("effort"),
            "downgrade_of": retry_of,
            "reason_code": downgrade_context.get("reason_code"),
            "authorization_ref": downgrade_context.get("authorization_ref"),
        }
    if not downgrade_context:
        worker["downgraded"] = False
        adapter = _adapter(worker_id)
        worker.setdefault("model_evidence", {})["requested"] = {
            "model": adapter.selected_model(config),
            "effort": adapter.selected_effort(config),
            "source": "agent_config",
        }
    _reset_attempt_model_evidence(worker)  # GA-005: fresh attempt facts, no inheritance
    if lifecycle.has_event_stream(run):
        lifecycle.append_run_event(
            run,
            "REPLAY_REQUESTED",
            {
                "attempt_id": attempt_id,
                "slot": slot,
                "attempt_no": attempt_no,
                "retry_of": retry_of,
                "from_effort": planned_from_effort if downgrade_context else None,
                "to_effort": effort_override,
                "reason_code": (downgrade_context or {}).get("reason_code"),
                "authorization_ref": (downgrade_context or {}).get("authorization_ref"),
                "task_hash": run.manifest["task_sha256"],
                "config_hash": config_hash,
            },
            key=f"replay:{attempt_id}",
            slot=slot,
            attempt_id=attempt_id,
        )
        lifecycle.append_run_event(
            run,
            "ATTEMPT_CREATED",
            {
                "attempt_id": attempt_id,
                "slot": slot,
                "attempt_no": attempt_no,
                "retry_of": retry_of,
                "from_effort": planned_from_effort if downgrade_context else None,
                "to_effort": effort_override,
                "reason_code": (downgrade_context or {}).get("reason_code"),
                "authorization_ref": (downgrade_context or {}).get("authorization_ref"),
                "config_hash": config_hash,
            },
            key=f"attempt-created:{attempt_id}",
            slot=slot,
            attempt_id=attempt_id,
        )
        # EXTERNAL_INTENT is created by the pre-launch reservation below.
    heartbeat_stop, heartbeat_thread = _start_heartbeat(
        run, {worker_id: attempt_id}, spec.pid_file, config.heartbeat_interval_seconds
    )
    try:
        result = Scheduler(1).run(
            [spec],
            on_update=None,
            on_result=lambda res: _apply_attempt_model_evidence(worker, res.envelope, attempt_root),
        )[0]
    finally:
        heartbeat_stop.set()
        heartbeat_thread.join(timeout=2)
    if result.launch_refused:
        run.manifest["workers"][worker_id] = previous_worker_snapshot
        if lifecycle.has_event_stream(run):
            lifecycle.append_run_event(
                run,
                "ATTEMPT_ABORTED_BEFORE_LAUNCH",
                {
                    "attempt_id": attempt_id,
                    "slot": slot,
                    "retry_of": retry_of,
                    "reason": result.reason,
                },
                key=f"attempt-aborted:{attempt_id}",
                slot=slot,
                attempt_id=attempt_id,
            )
        run.save_manifest()
        raise SlotError(f"replay launch refused: {result.reason}")
    if lifecycle.has_event_stream(run):
        lifecycle.append_run_event(
            run,
            "WORKER_FINISHED",
            {
                "attempt_id": attempt_id,
                "status": result.status,
                "reason": result.reason,
                "exit_code": result.returncode,
                "cleanup_verified": result.cleanup_verified,
            },
            key=f"worker-finished:{attempt_id}",
            attempt_id=attempt_id,
        )
        ticket = retry_tickets.get(attempt_id)
        if ticket is None:
            raise RuntimeError(
                f"replay {attempt_id} launched without a durable spawn reservation"
            )
        from .runtime.tickets import settle_external_call

        settle_external_call(
            run,
            ticket,
            status=_worker_settlement_status(result.status),
            usage={"returncode": result.returncode},
            error_class=(result.reason or result.status or None),
        )
    worker.update(
        {
            "status": result.status,
            "returncode": result.returncode,
            "reason": result.reason,
            "elapsed_seconds": result.elapsed_seconds,
            "cleanup_verified": result.cleanup_verified,
            "current_attempt_id": attempt_id,
            "eligible": None,
            "verification_status": None,
        }
    )
    _validate_attempt_outcome("RUNNING", result.status)
    if result.envelope is not None:
        _apply_attempt_model_evidence(worker, result.envelope, attempt_root)
    else:
        _apply_attempt_model_evidence(worker, None, attempt_root)
    _record_attempt_usage(run, result, attempt_id)
    try:
        frozen = freeze_workspace(workspace)
        verification = verify_candidate(frozen, config)
        worker["verification_status"] = verification["status"]
        worker["verification"] = verification
        _atomic_json(frozen.archive_dir / "verification" / "verification.json", verification)
        current = run.run_dir / "workers" / worker_id
        import shutil

        if current.exists() and retry_of:
            preserved = run.run_dir / "attempts" / retry_of / "previous-view"
            if not preserved.exists():
                preserved.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                shutil.copytree(current, preserved)
        if current.exists():
            shutil.rmtree(current)
        current.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copytree(frozen.snapshot_dir, current / "snapshot")
    except Exception as exc:
        worker["verification_status"] = "INTEGRITY_FAILED"
        worker["verification"] = {"status": "INTEGRITY_FAILED", "reason": str(exc)}
        run.manifest["integrity_events"].append({"worker": worker_id, "type": "REPLAY_FREEZE_FAILED", "detail": str(exc)})
    run.save_manifest()
    if not finalize:
        run.save_public_status()
        return {
            "run_id": run.manifest["run_id"],
            "slot": slot,
            "attempt_id": attempt_id,
            "attempt_no": attempt_no,
            "quorum": None,
            "worker_state": worker.get("status"),
        }
    # CR-015: a sibling attempt may still be in flight. Finalizing now would
    # freeze a premature quorum (without the sibling) and flip the run to
    # AWAITING_JUDGE/FAILED behind a running worker — leave aggregation open
    # for the normal run finalization instead.
    active_siblings = [
        other_id
        for other_id, other in run.manifest["workers"].items()
        if other_id != worker_id and other.get("status") in {"PENDING", "STARTING", "RUNNING"}
    ]
    if active_siblings:
        run.save_public_status()
        return {
            "run_id": run.manifest["run_id"],
            "slot": slot,
            "attempt_id": attempt_id,
            "attempt_no": attempt_no,
            "quorum": None,
            "worker_state": worker.get("status"),
            "finalize_deferred": True,
        }
    from .results import finalize_results

    quorum = finalize_results(run, root)
    if quorum["valid_count"] == 0:
        _set_run_state(run, "FAILED", reason="no_valid_quorum")
    elif _team_integration_gate(run, quorum):
        pass
    else:
        from .judge_packet import build_judge_packet

        build_judge_packet(run, root)
        _set_run_state(run, "AWAITING_JUDGE", reason="judge_packet_built")
    return {
        "run_id": run.manifest["run_id"],
        "slot": slot,
        "attempt_id": attempt_id,
        "attempt_no": attempt_no,
        "quorum": quorum,
        "worker_state": worker.get("status"),
    }


def _auto_downgrade_once(run: Run, root: str | Path, config: ArenaConfig, results: list[WorkerResult]) -> None:
    """Authorized business-only, evidence-gated one-step effort downgrade."""
    policy = config.effort_downgrade
    if policy.get("mode") != "business" or policy.get("authorized") is not True:
        return
    if policy.get("max_auto_downgrades", 0) < 1:
        return
    from .runtime import lifecycle
    from .runtime.events import replay as replay_events
    from .runtime.model_evidence import models_match
    from .strategy.effort_policy import plan_effort_downgrade

    root = Path(root).resolve()
    slot_by_worker = {worker: slot for slot, worker in run.slot_to_worker.items()}
    events = replay_events(run.run_dir / "events.jsonl") if lifecycle.has_event_stream(run) else []
    finished = {
        record.payload.get("attempt_id")
        for record in events
        if record.event["kind"] == "WORKER_FINISHED"
    }
    for result in results:
        worker_id = result.worker_id
        worker = run.manifest["workers"][worker_id]
        if worker.get("status") not in {"FAILED", "TIMEOUT"} or worker.get("downgraded"):
            continue
        attempt_id = worker.get("current_attempt_id")
        if not attempt_id or worker.get("cleanup_verified") is not True or attempt_id not in finished:
            continue
        reason_code = _normalized_failure_reason(worker.get("reason"))
        if reason_code not in policy.get("allowed_reason_codes", []):
            continue
        attempt_dir = run.run_dir / "attempts" / str(attempt_id)
        try:
            attempt_evidence = json.loads((attempt_dir / "model-evidence.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        correlation = attempt_evidence.get("magpie_correlation") if isinstance(attempt_evidence, dict) else None
        observed = attempt_evidence.get("observed") if isinstance(attempt_evidence, dict) else None
        if (
            not isinstance(correlation, dict)
            or correlation.get("status") != "matched"
            or correlation.get("efforts_complete") is not True
            or correlation.get("models_complete") is not True
            or correlation.get("served_efforts") != ["high"]
            or not isinstance(correlation.get("models"), list)
            or len(correlation.get("models", [])) != 1
            # CR-030: compare the EFFECTIVE model (agent override -> policy
            # override), not the raw agent config field.
            or not models_match(_adapter(worker_id).selected_model(config), correlation["models"][0])
            or not isinstance(observed, dict)
            or observed.get("source") != "magpie_usage_log"
            or observed.get("effort") != "high"
            or not models_match(_adapter(worker_id).selected_model(config), observed.get("model"))
        ):
            continue
        prior = sum(
            1
            for record in events
            if record.event["kind"] == "REPLAY_REQUESTED"
            and record.payload.get("slot") == slot_by_worker.get(worker_id)
            and record.payload.get("to_effort")
            and record.payload.get("attempt_id") in finished
        )
        plan = plan_effort_downgrade(
            config.agents[worker_id].model or "",
            "high",
            reason_code,
            {"attempt_id": attempt_id},
            prior,
            True,
            True,
        )
        if plan["status"] != "planned":
            continue
        log_ref = None
        log_excerpt = None
        for candidate in ("stdout.raw", "stderr.log"):
            path = attempt_dir / candidate
            if not path.is_file():
                continue
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                excerpt = line.strip()
                if reason_code in excerpt and len(excerpt) >= 8:
                    log_ref, log_excerpt = candidate, excerpt
                    break
            if log_ref:
                break
        if not log_ref:
            continue
        try:
            replay_slot(
                root,
                run.manifest["run_id"],
                slot_by_worker[worker_id],
                effort_override=plan["to_effort"],
                downgrade_context={
                    "reason_code": reason_code,
                    "authorization_ref": policy.get("authorization_ref"),
                    "evidence": {
                        "attempt_id": attempt_id,
                        "reason_code": reason_code,
                        "log_ref": log_ref,
                        "log_excerpt": log_excerpt,
                    },
                },
                finalize=False,
            )
        except Exception as exc:
            lifecycle.append_run_event(
                run,
                "AUTO_DOWNGRADE_SKIPPED",
                {
                    "worker_id": worker_id,
                    "attempt_id": attempt_id,
                    "reason_code": reason_code,
                    "detail": str(exc),
                },
                key=f"auto-downgrade-skipped:{attempt_id}",
                slot=slot_by_worker.get(worker_id),
                attempt_id=str(attempt_id),
            )
            run.save_manifest()
            # CR-030: one worker's refused replay must not abort the loop —
            # the remaining eligible workers still get their downgrade.
            continue
        fresh = load_run(root, run.manifest["run_id"])
        run.manifest = fresh.manifest
        run.slot_to_worker = fresh.slot_to_worker
        lifecycle.append_run_event(
            run,
            "AUTO_DOWNGRADE_COMPLETED",
            {
                "worker_id": worker_id,
                "from_attempt": attempt_id,
                "to_effort": plan["to_effort"],
                "reason_code": reason_code,
            },
            key=f"auto-downgrade-completed:{attempt_id}",
            slot=slot_by_worker.get(worker_id),
            attempt_id=str(attempt_id),
        )
        run.save_manifest()


def _cleanup_worker_groups(run: Run) -> None:
    try:
        entries = json.loads((run.run_dir / "worker-pids.json").read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return
    for entry in entries.values():
        cancel_process(int(entry.get("pid", 0)), str(entry.get("start_token", "")))


def run_existing(root: str | Path, run_id: str) -> None:
    run = load_run(root, run_id)
    # GA-003: _run is a recovery entry only; terminal runs/attempts are immutable.
    terminal_worker_states = {
        "SUCCESS", "FAILED", "BLOCKED", "TIMEOUT", "CANCELLED", "INTERRUPTED", "PARTIAL",
    }
    # R01 I3: with an event stream the DERIVED state is the authority — a
    # forged manifest["state"]="RUNNING" must not make a non-recoverable run
    # (PREFLIGHT/JUDGING/VERDICT_FROZEN) executable again.
    from .runtime.lifecycle import canonical_state, has_event_stream

    has_stream = has_event_stream(run)
    canonical = canonical_state(run)
    if has_stream:
        if canonical in {
            "COMPLETED", "BLOCKED", "FAILED", "CANCELLED", "INTERRUPTED",
        }:
            raise RunRecoveryError(
                f"_run refused: run is terminal (authoritative={canonical})"
            )
    elif run.manifest.get("state") in TERMINAL_STATES or canonical in {
        "COMPLETED", "BLOCKED", "FAILED", "CANCELLED", "INTERRUPTED",
    }:
        raise RunRecoveryError(
            f"_run refused: run is terminal (state={run.manifest.get('state')}, run_state={canonical})"
        )
    if has_stream:
        if canonical not in {"QUEUED", "RUNNING"}:
            raise RunRecoveryError(f"_run refused: run state {canonical} is not recoverable")
    elif canonical not in {None, "QUEUED", "RUNNING"} and run.manifest.get("state") not in {"RUNNING", "STARTING"}:
        raise RunRecoveryError(f"_run refused: run state {canonical} is not recoverable")
    runtime = json.loads((run.run_dir / "worker-runtime.json").read_text(encoding="utf-8"))
    config = config_from_dict(run.manifest["config"])
    strategy = str(run.manifest.get("strategy") or "race")
    active_ids = [
        item["worker_id"]
        for item in runtime["workers"]
        if run.manifest["workers"].get(item["worker_id"], {}).get("status")
        not in terminal_worker_states
    ]
    if not active_ids:
        raise RunRecoveryError("_run refused: all attempts are terminal")
    from .runtime import lifecycle as _lifecycle

    if _lifecycle.has_event_stream(run):
        from .runtime.events import replay as _replay

        intents: dict[str, int] = {}
        results: set[str] = set()
        for record in _replay(run.run_dir / "events.jsonl"):
            kind = record.event["kind"]
            if kind == "EXTERNAL_INTENT":
                intents[str(record.payload.get("operation_id"))] = record.seq
            elif kind == "EXTERNAL_RESULT":
                results.add(str(record.payload.get("operation_id")))
            elif kind == "WORKER_FINISHED":
                results.add(f"spawn:{record.payload.get('attempt_id')}")
        unknown = [operation for operation in intents if operation not in results]
        if unknown:
            raise RunRecoveryError(
                "_run refused: intent(s) without result require explicit operator resolution "
                f"(no auto-resend): {sorted(unknown)}"
            )

    # P2-4: only a recovery that has passed every refusal check may register
    # itself and take over SIGTERM/SIGINT. This happens immediately before the
    # scheduling try/finally below, so a failure while BUILDING the specs can
    # never leave the caller's pid/handlers hijacked.
    specs: list[WorkerSpec] = []
    workspaces: dict[str, PreparedWorkspace] = {}
    # F-R05a/S11: ONE run-scoped ledger is the reservation authority. Worker
    # launches reserve CLI + logical quota BEFORE Popen; finalization later only
    # summarizes the durable events (it never charges workers again).
    from .strategy.budget import strategy_ledger

    # RC13: a run's FIRST frozen plan is written when a worker reserves CLI
    # quota. Freeze it with the canonical role plan's caps (Deep 11/12,
    # Standard direct/review/race 1/2..5/6) instead of the looser
    # strategy-level budget, so the ONE plan every later ledger adopts actually
    # enforces the frozen role plan. team/hybrid keep their explicit strategy
    # budgets because those strategies may reserve additional waves by design.
    worker_role_plan = (run.manifest.get("execution_plan") or {}).get("role_plan") or {}
    worker_planned, worker_hard = _worker_budget_caps(run, config)
    worker_ledger = strategy_ledger(
        strategy, config, ledger_path=run.run_dir / "budget-ledger.json",
        run_stream=run.run_dir / "events.jsonl",
        planned_logical_calls=worker_planned,
        hard_cap=worker_hard,
        plan_metadata={
            "run_id": run.manifest["run_id"],
            "strategy": strategy,
            "role_plan": worker_role_plan,
        },
    )
    spawn_tickets: dict[str, Any] = {}
    spawn_lock = threading.Lock()
    for item in runtime["workers"]:
        if item["worker_id"] not in active_ids:
            continue
        worker_id = item["worker_id"]
        attempt_id = f"{run.manifest['run_id']}-{worker_id}-1"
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
                on_launch=_worker_spawn_reservation(
                    run,
                    worker_ledger,
                    attempt_id=attempt_id,
                    worker_id=worker_id,
                    request={
                        "argv": item["argv"],
                        "task_sha256": item.get("task_sha256", ""),
                        "workspace_type": item["workspace_type"],
                    },
                    tickets=spawn_tickets,
                    lock=spawn_lock,
                ),
            )
        )

    def _slot_cancel_committed_on_disk(worker_id: str) -> tuple[bool, bool | None]:
        # cancel_slot() runs in ANOTHER process. Its CANCELLED manifest write can
        # race this runner's own write, so the durable CANCEL_REQUESTED event is
        # the authority: once it exists the slot is cancelled for good.
        try:
            disk = load_run(root, run_id)
            worker_state = (disk.manifest["workers"].get(worker_id) or {}).get("status")
            if worker_state == "CANCELLED":
                return True, True
            events_path = disk.run_dir / "events.jsonl"
            if not events_path.exists():
                return False, None
            attempt_id = (disk.manifest["workers"].get(worker_id) or {}).get("current_attempt_id") or f"{disk.manifest['run_id']}-{worker_id}-1"
            requested = False
            cancelled_verified = None
            for line in events_path.read_text(encoding="utf-8").splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                payload = event.get("payload") or {}
                if event.get("kind") == "CANCEL_REQUESTED" and payload.get("attempt_id") == attempt_id:
                    requested = True
                elif (
                    event.get("kind") == "ATTEMPT_CANCELLED"
                    and payload.get("attempt_id") == attempt_id
                ):
                    # CR-026: the committed event is the cleanup fact — never
                    # infer cleanup_verified=True from CANCEL_REQUESTED alone.
                    cancelled_verified = bool(payload.get("cleanup_verified"))
            if cancelled_verified is not None:
                return True, cancelled_verified
            return requested, None
        except Exception:
            return False, None

    def on_update(worker_id: str, status: str) -> None:
        if status in {"CANCELLED", "INTERRUPTED"}:
            update_worker_status(run, worker_id, status=status)
            return
        committed, cancel_verified = _slot_cancel_committed_on_disk(worker_id)
        if committed or run.manifest["workers"][worker_id].get("status") == "CANCELLED":
            # CR-026: cleanup_verified comes from the committed ATTEMPT_CANCELLED
            # event. While only CANCEL_REQUESTED exists the cancel is still in
            # flight: the slot leaves the pool as INTERRUPTED with unverified
            # cleanup instead of a fabricated verified CANCELLED.
            run.manifest["workers"][worker_id].update(
                {
                    "status": "CANCELLED" if cancel_verified else "INTERRUPTED",
                    "cleanup_verified": bool(cancel_verified),
                    "eligible": False,
                }
            )
            run.save_manifest()
            update_public_status(run)
            return
        update_worker_status(run, worker_id, status=status)
        # R01: worker updates must not rewrite run state — RUNNING was already
        # committed through the event path; only the heartbeat view moves here.
        update_public_status(run)

    from .runtime import lifecycle
    from .runtime.telemetry import TelemetryStore, record_summary

    lifecycle_ok = lifecycle.has_event_stream(run)
    slot_by_worker = {worker_id: slot for slot, worker_id in run.slot_to_worker.items()}
    telemetry = TelemetryStore(run.run_dir, max_bytes=config.telemetry_max_bytes) if lifecycle_ok else None

    def on_update_with_telemetry(worker_id: str, status: str) -> None:
        on_update(worker_id, status)
        if telemetry is not None:
            slot = slot_by_worker.get(worker_id, "?")
            telemetry.record(
                slot=slot,
                kind="WORKER_STATUS",
                summary=status,
                # CR-004: telemetry is replayed to public SSE subscribers. The
                # attempt id must stay anonymous until blind reveal — the raw
                # worker_id would disclose which agent sits behind each slot.
                attempt_id=f"{run.manifest['run_id']}-slot-{slot}-1",
            )

    attempt_ids: dict[str, str] = {}
    if lifecycle_ok:
        for item in runtime["workers"]:
            worker_id = item["worker_id"]
            if worker_id not in active_ids:
                continue  # terminal attempt: never recreate or overwrite
            attempt_id = f"{run.manifest['run_id']}-{worker_id}-1"
            attempt_ids[worker_id] = attempt_id
            run.manifest["workers"][worker_id]["current_attempt_id"] = attempt_id
            lifecycle.append_run_event(
                run,
                "ATTEMPT_CREATED",
                {
                    "attempt_id": attempt_id,
                    "slot": slot_by_worker.get(worker_id),
                    "attempt_no": 1,
                    "retry_of": None,
                    "config_hash": item.get("task_sha256", ""),
                },
                key=f"attempt-created:{attempt_id}",
                slot=slot_by_worker.get(worker_id),
                attempt_id=attempt_id,
            )
            # The EXTERNAL_INTENT is created by the pre-launch reservation
            # (immediately before Popen), never for a worker that does not run.

    # P2-4: register as the runner and take over SIGTERM/SIGINT only after
    # every refusal check AND spec construction succeeded. The actual spawn is
    # in the try/finally immediately below, so cancellation still finds us.
    run.manifest["runner"] = {"pid": os.getpid(), "start_token": pid_start_token(os.getpid())}
    run.save_manifest()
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

    heartbeat_stop = None
    heartbeat_thread = None

    def on_result(result) -> None:
        worker = run.manifest["workers"][result.worker_id]
        attempt_id = attempt_ids.get(result.worker_id) or f"{run.manifest['run_id']}-{result.worker_id}-1"
        worker.update({
            "status": result.status,
            "returncode": result.returncode,
            "reason": result.reason,
            "elapsed_seconds": result.elapsed_seconds,
            "cleanup_verified": result.cleanup_verified,
            "logs": result.log_paths,
        })
        _apply_attempt_model_evidence(
            worker, result.envelope, run.run_dir / "attempts" / attempt_id
        )
        run.save_manifest()

    try:
        heartbeat_stop, heartbeat_thread = _start_heartbeat(
            run, attempt_ids, run.run_dir / "worker-pids.json", config.heartbeat_interval_seconds
        )
        if strategy in {"team", "hybrid"} and run.manifest.get("execution_plan"):
            # C-T04: DAG nodes execute in topological WAVES via the same
            # core (no second Runner); failure propagates as
            # SKIPPED_DEPENDENCY_FAILED; concurrency within a wave.
            from .scheduler import Scheduler as _Scheduler
            from .scheduler import run_node_waves as _run_node_waves

            nodes = [
                {
                    "node_id": str(node.get("node_id")),
                    "task_ref": str(node.get("task_ref") or node.get("node_id")),
                    "dependencies": list(node.get("dependencies") or []),
                    "agent_ref": node.get("agent_ref"),
                }
                for node in (
                    run.manifest["execution_plan"].get("nodes")
                    if isinstance(run.manifest["execution_plan"], dict)
                    else []
                )
                if isinstance(run.manifest["execution_plan"], dict)
            ]
            if not nodes:
                nodes = [{"node_id": "n1", "task_ref": "default", "dependencies": []}]
            node_by_worker = {
                str(node.get("agent_ref")): str(node.get("node_id"))
                for node in nodes
                if node.get("agent_ref")
            }
            wave_specs: dict[str, list] = {}
            for spec in specs:
                wave_specs.setdefault(node_by_worker.get(str(spec.worker_id), "n1"), []).append(spec)

            all_results = []

            def run_wave(node):
                # wave_specs is keyed by node_id (worker -> node map built above);
                # agent_ref must never be used as the lookup key here.
                wave = wave_specs.get(node["node_id"], [])
                if not wave:
                    return {"ok": True, "status": "READY"}
                wave_outcomes = _Scheduler(config.max_concurrency).run(
                    wave, on_update=on_update_with_telemetry, on_result=on_result
                )
                all_results.extend(wave_outcomes)

                def _status_of(item):
                    if isinstance(item, dict):
                        return item.get("status")
                    return getattr(item, "status", None)

                # CR-014: only SUCCESS propagates. TIMEOUT/BLOCKED/CANCELLED/
                # INTERRUPTED are failures for downstream dependency purposes —
                # a half-done upstream node must not unlock its descendants.
                return {
                    "ok": bool(wave_outcomes) and all(_status_of(w) == "SUCCESS" for w in wave_outcomes),
                    "status": "READY",
                }

            wave_results = _run_node_waves(
                nodes, max_concurrency=config.max_concurrency, run_node=run_wave
            )
            results = all_results
            if any(not wave.get("ok") for wave in wave_results.values()):
                failed_nodes = [node_id for node_id, wave in wave_results.items() if not wave.get("ok")]
                # CR-014: record the failure but DO NOT return early — every
                # launched worker must still settle its spawn ticket, emit
                # WORKER_FINISHED, freeze its workspace, record usage and close
                # telemetry. The run-scoped integrity event vetoes eligibility
                # in finalize_results, so the run still ends FAILED.
                run.manifest["integrity_events"].append({"type": "DAG_WAVE_FAILED", "detail": failed_nodes})
                run.save_manifest()
                _set_run_state(run, "FAILED", reason="dag_wave_failed")
        else:
            results = Scheduler(config.max_concurrency).run(
                specs, on_update=on_update_with_telemetry, on_result=on_result
            )
    except BaseException:
        _cleanup_worker_groups(run)
        raise
    finally:
        if heartbeat_stop is not None:
            heartbeat_stop.set()
            heartbeat_thread.join(timeout=2)
        for signum, previous in previous_handlers.items():
            try:
                signal.signal(signum, previous)
            except (OSError, ValueError):
                pass
    success_count = 0
    for result in results:
        worker = run.manifest["workers"][result.worker_id]
        if result.launch_refused:
            # No process was started: this is a policy refusal, not a worker
            # outcome. Do not settle a spawn result (there is no intent) and do
            # not freeze a workspace that never changed.
            refusal = "budget_refused" if "cap" in result.reason else "launch_refused"
            worker.update({
                "status": "FAILED",
                "returncode": None,
                "reason": refusal,
                "launch_refusal_detail": result.reason[:500],
                "elapsed_seconds": result.elapsed_seconds,
                "cleanup_verified": True,
                "eligible": False,
                "logs": result.log_paths,
            })
            attempt_id = attempt_ids.get(
                result.worker_id, f"{run.manifest['run_id']}-{result.worker_id}-1"
            )
            if lifecycle_ok:
                lifecycle.append_run_event(
                    run,
                    "WORKER_LAUNCH_REFUSED",
                    {
                        "attempt_id": attempt_id,
                        "worker_id": result.worker_id,
                        "reason": refusal,
                        "detail": result.reason[:500],
                    },
                    key=f"launch-refused:{attempt_id}",
                    attempt_id=attempt_id,
                )
            run.save_manifest()
            run.save_public_status()
            continue
        _validate_attempt_outcome("RUNNING", result.status)
        # A slot cancel can commit while this worker is being killed; the dead
        # process then reports FAILED, which must not undo the operator's
        # cancel. The durable ATTEMPT_CANCELLED event is the authority for the
        # cleanup fact — CANCEL_REQUESTED alone proves intent, not cleanup
        # (CR-026: never fabricate cleanup_verified=True from intent).
        cancelled, cancel_verified = _slot_cancel_committed_on_disk(result.worker_id)
        if cancelled and cancel_verified:
            result.status = "CANCELLED"
            worker.update(
                {
                    "status": "CANCELLED",
                    "returncode": result.returncode,
                    "reason": "slot_cancel",
                    "elapsed_seconds": result.elapsed_seconds,
                    "cleanup_verified": True,
                    "eligible": False,
                    "logs": result.log_paths,
                }
            )
        elif cancelled:
            # CANCEL_REQUESTED seen but the cancel outcome is not committed
            # (or reported unverified cleanup): keep the operator's cancel,
            # record the process fact honestly.
            worker.update(
                {
                    "status": result.status,
                    "returncode": result.returncode,
                    "reason": result.reason or "slot_cancel",
                    "elapsed_seconds": result.elapsed_seconds,
                    "cleanup_verified": bool(cancel_verified),
                    "eligible": False,
                    "logs": result.log_paths,
                }
            )
        else:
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
        attempt_root = run.run_dir / "attempts" / attempt_ids.get(
            result.worker_id, f"{run.manifest['run_id']}-{result.worker_id}-1"
        )
        _apply_attempt_model_evidence(worker, result.envelope, attempt_root)
        _record_attempt_usage(run, result, attempt_ids[result.worker_id])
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
    if lifecycle_ok:
        for result in results:
            attempt_id = attempt_ids.get(result.worker_id)
            if not attempt_id or result.launch_refused:
                continue
            lifecycle.append_run_event(
                run,
                "WORKER_FINISHED",
                {
                    "attempt_id": attempt_id,
                    "status": result.status,
                    "reason": result.reason,
                    "exit_code": result.returncode,
                    "cleanup_verified": result.cleanup_verified,
                },
                key=f"worker-finished:{attempt_id}",
                attempt_id=attempt_id,
            )
            # F-R05a: settle the SAME reservation that was created before
            # launch; an interrupted worker keeps its reservation as unknown.
            ticket = spawn_tickets.get(attempt_id)
            if ticket is None:
                raise RuntimeError(
                    f"worker {attempt_id} launched without a durable spawn reservation"
                )
            from .runtime.tickets import settle_external_call

            settle_external_call(
                run,
                ticket,
                status=_worker_settlement_status(result.status),
                usage={"returncode": result.returncode},
                error_class=(result.reason or result.status or None),
            )
    _auto_downgrade_once(run, root, config, results)
    if telemetry is not None:
        telemetry.close()
        record_summary(
            run.run_dir / "events.jsonl",
            run_id=run.manifest["run_id"],
            slot="run",
            attempts=len(results),
            duration_seconds=sum(item.elapsed_seconds for item in results),
        )
    if run.manifest.get("workspace_type") == "Build":
        # BA05: per-candidate post-run verification before results finalize;
        # blocked cleanup fails the run (cleanup_uncertain), acceptance failure
        # marks the candidate ineligible (acceptance_failed). No auto-Apply.
        from .verification import verify_build_postrun

        postrun = verify_build_postrun(run, root, config)
        if postrun.get("blocked"):
            _set_run_state(run, "FAILED", reason="cleanup_uncertain")
            update_public_status(run)
            return
        for worker_id, verification in (postrun.get("results") or {}).items():
            if verification.get("status") in {"FAILED", "TIMEOUT"}:
                run.manifest["workers"][worker_id]["eligible"] = False
                run.manifest["workers"][worker_id]["postrun_reason"] = (
                    "acceptance_failed" if verification.get("status") == "FAILED" else "acceptance_timeout"
                )
        run.save_manifest()
    try:
        from .results import finalize_results
        from .judge_packet import build_judge_packet

        quorum = finalize_results(run, root)
        if quorum["valid_count"] == 0:
            _set_run_state(run, "FAILED", reason="no_valid_candidate")
            update_public_status(run)
            return
        _record_run_usage(run, root, str(run.manifest.get("strategy") or "race"))
        if _team_integration_gate(run, quorum):
            return
        # F-R02: the shared baseline is frozen from the frozen INPUTS before any
        # judge sees a candidate — and before the Standard review runs, so the
        # review grounds on it. A review/race run freezes the same content for
        # every candidate; the candidate hash is bound separately in each
        # JudgeReview.
        _freeze_shared_baseline(run)
        # Legacy state must not report COMPLETED before verdict freeze/reveal;
        # quorum.partial_quorum carries degradation instead (wait/poll race removed).
        build_judge_packet(run, root)
        try:
            from .config import config_from_dict as _config_from_dict

            deep_config = _config_from_dict(run.manifest["config"]).deep or {}
        except Exception:
            deep_config = {}
        strategy = run.manifest.get("strategy") or "race"
        if strategy in {"review", "debate"}:
            from .review import run_review

            # R06: budgets come from the frozen run config (CLI/Web-agreed
            # caps win over defaults); no rank — review/judges never rank.
            review_budgets = None
            try:
                from .config import config_from_dict as _cf

                review_budgets = _cf(run.manifest.get("config") or {}).review
            except Exception:
                review_budgets = None
            # F-R01/F-R05a: the Standard review charges the SAME run-scoped
            # ledger as the Deep chain and passes the Run so every real request
            # reserves a durable EXTERNAL_INTENT before it is sent.
            from .strategy.budget import strategy_ledger

            # RC09: the frozen role plan (not an ad-hoc len(workers)+8) sets the
            # logical caps. Run config / deep config may only TIGHTEN them.
            role_plan = _frozen_role_plan(run)
            deep_review = run.manifest.get("review_depth") == "Deep"
            deep_config: dict = {}
            _frozen_config = None
            if deep_review:
                try:
                    from .config import config_from_dict as _cf

                    _frozen_config = _cf(run.manifest.get("config") or {})
                    deep_config = _frozen_config.deep or {}
                except Exception:
                    _frozen_config = None
                    deep_config = {}
            planned_calls, hard_cap = _budget_caps_from_role_plan(run, role_plan, deep_config)
            review_ledger = strategy_ledger(
                strategy, run_config_for_ledger(run),
                planned_logical_calls=planned_calls,
                hard_cap=hard_cap,
                ledger_path=run.run_dir / "budget-ledger.json",
                run_stream=run.run_dir / "events.jsonl",
                plan_metadata={
                    "run_id": run.manifest["run_id"],
                    "strategy": strategy,
                    "role_plan_hash": (run.manifest.get("execution_plan") or {}).get("role_plan_hash"),
                    "planned_logical_calls": planned_calls,
                    "hard_cap": hard_cap,
                },
            )
            from .review.evaluators import resolve_judge_evaluator

            review_evaluator, review_evaluator_reason = resolve_judge_evaluator(
                run_config_for_ledger(run), run.run_dir, run=run, ledger=review_ledger,
            )
            report = run_review(
                run.run_dir, root, strategy=strategy, budgets=review_budgets,
                evaluator=review_evaluator, evaluator_reason=review_evaluator_reason,
                evaluator_source=(
                    "http_api" if review_evaluator is not None and review_evaluator_reason is None
                    else None
                ),
                ledger=review_ledger, run=run,
                # RC09: Deep performs the ONE Evidence/Domain batch itself over
                # the post-correction snapshot; never run Standard AI first.
                evaluate=not deep_review,
            )
            run.manifest["review"] = {
                "completed": report["completed"],
                "deterministic_failure": report["deterministic_failure"],
                "reason": report.get("reason"),
                "rank": report.get("rank"),
                "evidence_domain_source": report["evidence_domain"]["evaluator_source"],
                "claims_required": len(report["evidence_domain"]["claims_required"]),
                "claims_answered": len(report["evidence_domain"]["claims_answered"]),
            }
            run.save_manifest()
            lifecycle.append_run_event(
                run,
                "REVIEW_COMPLETED",
                {
                    "completed": report["completed"],
                    "incomplete": report["incomplete"],
                    "reason": report.get("reason"),
                    "deterministic_failure": report["deterministic_failure"],
                    "rubric_id": report["rubric_id"],
                    "rubric_version": report["rubric_version"],
                    "rubric_hash": report["rubric_hash"],
                    "evidence_domain_source": report["evidence_domain"]["evaluator_source"],
                },
                key=f"review-completed:{run.manifest['run_id']}:run",
                visibility="private",
            )
            if deep_review:
                # BB02/RC09: the Deep orchestrator executes the single frozen
                # role plan. Its ONE Evidence/Domain batch is merged back into
                # review/report.json (the artifact freeze re-reads); four extra
                # judge scorecards are gone, so 4 workers + 7 role calls stays
                # inside the 11/12 plan.
                from .review.deep import run_deep_review
                from .review.evidence import finalize_deep_review
                from .strategy.budget import strategy_ledger

                strategy_led = strategy_ledger(
                    strategy, run_config_for_ledger(run),
                    planned_logical_calls=planned_calls,
                    hard_cap=hard_cap,
                    ledger_path=run.run_dir / "budget-ledger.json",
                    run_stream=run.run_dir / "events.jsonl",
                    plan_metadata={
                        "run_id": run.manifest["run_id"],
                        "strategy": strategy,
                        "role_plan_hash": (run.manifest.get("execution_plan") or {}).get("role_plan_hash"),
                        "planned_logical_calls": planned_calls,
                        "hard_cap": hard_cap,
                    },
                )
                # R08 production chain: Deep stages run on a REAL evaluator when
                # the judge HTTP adapter is configured in the frozen run config;
                # otherwise the evaluator is None and Deep stays INCOMPLETE.
                from .review.evaluators import resolve_judge_evaluator as _resolve_judge

                judge_evaluator, evaluator_reason = _resolve_judge(
                    _frozen_config, run.run_dir,
                    run=run, ledger=strategy_led, charge_budget=False,
                )
                deep_report = run_deep_review(
                    run.run_dir,
                    ledger=strategy_led,
                    top_k=int(deep_config.get("top_k", 5)),
                    planned_logical_calls=planned_calls,
                    hard_cap=hard_cap,
                    wall_clock_seconds=int(deep_config.get("wall_clock_seconds", 1800)),
                    concurrency=int(deep_config.get("concurrency", 4)),
                    judge_evaluator=judge_evaluator,
                )
                final_report = finalize_deep_review(run.run_dir, deep_report)
                arbitration_dir = run.run_dir / "review" / "arbitration"
                run.manifest["review"] = {
                    "completed": final_report["completed"],
                    "deterministic_failure": final_report.get("deterministic_failure"),
                    "reason": final_report.get("reason"),
                    "rank": None,
                    "evidence_domain_source": final_report["evidence_domain"]["evaluator_source"],
                    "claims_required": len(final_report["evidence_domain"]["claims_required"]),
                    "claims_answered": len(final_report["evidence_domain"]["claims_answered"]),
                    "deep": {
                        "completed": deep_report.completed,
                        "incomplete": deep_report.incomplete,
                        "reason": deep_report.reason,
                        "evaluator_source": (
                            "http_api" if judge_evaluator is not None
                            else f"none: {evaluator_reason}"
                        ),
                        "arbitration_recorded": arbitration_dir.exists()
                        and bool(list(arbitration_dir.glob("*.json"))),
                        # M10: "recorded arbitrations" alone claimed completion when every
                        # verdict was an unresolved placeholder — resolved verdicts are
                        # counted separately so operators can tell them apart.
                        "arbitration_resolved": _count_resolved_arbitrations(arbitration_dir),
                    },
                }
                run.save_manifest()
                lifecycle.append_run_event(
                    run,
                    "REVIEW_COMPLETED",
                    {
                        "completed": final_report["completed"],
                        "incomplete": final_report["incomplete"],
                        "reason": final_report.get("reason"),
                        "deterministic_failure": final_report.get("deterministic_failure"),
                        "rubric_id": final_report.get("rubric_id"),
                        "rubric_version": final_report.get("rubric_version"),
                        "rubric_hash": final_report.get("rubric_hash"),
                        "evidence_domain_source": final_report["evidence_domain"]["evaluator_source"],
                        "single_evidence_domain_batch": True,
                    },
                    key=f"review-final:{run.manifest['run_id']}",
                    visibility="private",
                )
                if deep_report.completed:
                    lifecycle.append_run_event(
                        run,
                        "DEEP_REVIEW_COMPLETED",
                        run.manifest["review"]["deep"],
                        key=f"deep-completed:{run.manifest['run_id']}",
                        visibility="private",
                    )
                else:
                    lifecycle.append_run_event(
                        run,
                        "DEEP_REVIEW_INCOMPLETE",
                        run.manifest["review"]["deep"],
                        key=f"deep-incomplete:{run.manifest['run_id']}",
                        visibility="private",
                    )
        _set_run_state(run, "AWAITING_JUDGE", reason="judge_packet_built")
    except Exception as exc:
        run.manifest["integrity_events"].append({"type": "JUDGE_PACKET_FAILED", "detail": str(exc)})
        _set_run_state(run, "FAILED", reason="judge_packet_failed")


def _frozen_role_plan(run) -> dict:
    """The ONE role plan this run is allowed to execute (RC09).

    Recomputes the canonical plan from the frozen strategy/depth and compares
    the stored copy. A rewritten/expanded role list is refused instead of
    silently granting extra logical calls.
    """
    import hashlib
    import json as _json

    from .review.panel import deep_role_plan, standard_role_plan

    strategy = str(run.manifest.get("strategy") or "race")
    depth = str(run.manifest.get("review_depth") or "Standard")
    expected = deep_role_plan(strategy) if depth == "Deep" else standard_role_plan(strategy)
    expected_hash = hashlib.sha256(
        _json.dumps(expected, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    ).hexdigest()
    plan = (run.manifest.get("execution_plan") or {}).get("role_plan")
    stored_hash = (run.manifest.get("execution_plan") or {}).get("role_plan_hash")
    if not isinstance(plan, dict):
        raise RuntimeError("frozen execution plan carries no role plan")
    if stored_hash != expected_hash:
        raise RuntimeError("frozen role plan does not match the canonical plan for this strategy/depth")
    if plan != expected:
        raise RuntimeError("frozen role plan content was altered")
    return plan


def _budget_caps_from_role_plan(run, role_plan: dict, deep_config: dict | None = None) -> tuple[int, int]:
    """Freeze the logical caps: canonical plan ∩ run config ∩ deep config."""
    caps = (run_config_for_ledger(run).strategy_budget or {}).get(
        str(run.manifest.get("strategy") or "race")
    ) or {}
    planned = int(role_plan.get("planned_logical_calls") or 1)
    hard = int(role_plan.get("hard_cap") or planned)
    if caps:
        planned = min(planned, int(caps.get("logical_calls", planned)))
        hard = min(hard, int(caps.get("hard_cap", hard)))
    if deep_config:
        planned = min(planned, int(deep_config.get("planned_logical_calls", planned)))
        hard = min(hard, int(deep_config.get("hard_cap", hard)))
    hard = max(hard, planned)
    return planned, hard


def _worker_budget_caps(run, config) -> tuple[int | None, int | None]:
    """Caps the FIRST frozen plan must carry, or (None, None) to keep strategy.

    RC13: workers reserve CLI quota before review exists, and the first
    reservation freezes the run's ONE plan. For a Deep run that plan must
    already be the canonical 11/12 (role plan ∩ strategy ∩ deep), otherwise
    every later ledger adopts the looser strategy-level 12/13 and the 11+1
    contract is not actually enforced. Standard direct/review/race use their
    canonical plans too; team/hybrid keep their explicit strategy budgets
    because those strategies may reserve additional waves/retries by design.
    """
    depth = str(run.manifest.get("review_depth") or "Standard")
    strategy = str(run.manifest.get("strategy") or "race")
    if depth != "Deep" and strategy not in {"direct", "review", "race"}:
        return None, None
    role_plan = (run.manifest.get("execution_plan") or {}).get("role_plan")
    if not isinstance(role_plan, dict) or not role_plan:
        return None, None
    deep_config = (getattr(config, "deep", None) or {}) if depth == "Deep" else None
    return _budget_caps_from_role_plan(run, role_plan, deep_config)


def _freeze_shared_baseline(run) -> None:
    """F-R02: freeze ONE content-bearing baseline before any judge scores.

    Derived from the frozen inputs (task / evidence snapshot / rubric /
    extractor) — never from candidate output, and never gated on a candidate
    hash (09 §C: candidate integrity belongs to ClaimSnapshot/JudgeReview). A
    failure here is recorded as an integrity event and leaves the baseline
    absent, which the review reports as ``REVIEW_INCOMPLETE``; it never
    fabricates a baseline.
    """
    strategy = run.manifest.get("strategy") or "race"
    if strategy not in {"review", "debate"}:
        return
    try:
        import hashlib

        from .review.baseline import freeze_baseline
        from .review.rubric import build_rubric

        task_path = run.run_dir / "task.md"
        task_hash = hashlib.sha256(task_path.read_bytes()).hexdigest() if task_path.exists() else ""
        rubric = build_rubric(run.manifest.get("workspace_type") or "Document")
        # The AUTHORITATIVE input hash is the frozen INGEST_FROZEN snapshot hash
        # (the manifest-summary carries no such key — reading it there always
        # yielded "", silently downgrading to a re-derived value and giving one
        # run two different "snapshot hashes").
        input_snapshot_hash = str(
            (run.manifest.get("evidence") or {}).get("snapshot_hash")
            or (run.manifest.get("evidence") or {}).get("input_snapshot_id")
            or ""
        )
        summary = {}
        try:
            import json as _json

            summary = _json.loads((run.run_dir / "evidence" / "manifest-summary.json").read_text(encoding="utf-8"))
        except Exception:
            summary = {}
        freeze_baseline(
            run.run_dir,
            task_hash=task_hash,
            input_snapshot_hash=input_snapshot_hash,
            rubric=rubric,
            extractor_version=str(summary.get("extractor_version") or ""),
        )
    except Exception as exc:
        run.manifest.setdefault("integrity_events", []).append(
            {"type": "BASELINE_FREEZE_FAILED", "detail": str(exc)}
        )
        run.save_manifest()


def _worker_spawn_reservation(run, ledger, *, attempt_id: str, worker_id: str,
                              request: dict, tickets: dict, lock) -> Any:
    """Build the pre-Popen reservation callback for one worker attempt.

    F-R05a/S11: the durable intent and the CLI/logical reservation are created
    together immediately BEFORE launch, so an over-cap worker never starts and
    a crash after launch leaves a reserved, evidenced intent. A pre-existing
    spawn intent means the launch may already have happened — refusal (never a
    silent second launch).
    """
    def _reserve() -> None:
        from .runtime.tickets import reserve_external_call

        ticket = reserve_external_call(
            run,
            ledger,
            stage="worker",
            kind="cli",
            request={"attempt_id": attempt_id, "worker_id": worker_id, **request},
            operation_id=f"spawn:{attempt_id}",
            counters={"cli_invocations": 1, "logical_stage_calls": 1},
        )
        if ticket.is_replay:
            raise RuntimeError(
                f"spawn intent for {attempt_id} already exists; refusing a duplicate launch"
            )
        with lock:
            tickets[attempt_id] = ticket
    return _reserve


def _worker_settlement_status(worker_status: str) -> str:
    """Map a process outcome to the ticket status vocabulary (10 §2)."""
    if worker_status == "SUCCESS":
        return "success"
    if worker_status in {"INTERRUPTED", "UNKNOWN"}:
        return "unknown"
    return "known_failure"


def run_config_for_ledger(run):
    """Resolve the run config for strategy-budget caps (single authority)."""
    from .config import config_from_dict as _config_from_dict

    try:
        return _config_from_dict(run.manifest.get("config") or {})
    except Exception:
        from .config import default_config as _default

        return _default()


def _observed_cli_invocations(run) -> int:
    """Actual CLI launches: durable kind=cli intents when a stream exists.

    A legacy/synthetic run without an event stream falls back to the configured
    worker count so finalization can still report an observed over-cap; it is a
    usage fact only, never a second budget charge.
    """
    stream = Path(run.run_dir) / "events.jsonl"
    try:
        if stream.exists():
            from .runtime.events import replay

            intents = [
                record.event for record in replay(stream)
                if record.event.get("kind") == "EXTERNAL_INTENT"
                and (record.event.get("payload") or {}).get("kind") == "cli"
            ]
            if intents:
                return len(intents)
    except Exception:
        pass
    return len(run.manifest.get("workers") or {})


def _worker_attempt_usage_records(run) -> int:
    """CR-002: number of per-attempt usage records already on disk.

    Finalization must not write a second ``cli_invocations`` record when every
    observed CLI launch already has its own ``scope="worker_attempt"`` record —
    that double-counts launches in usage.jsonl (one launch, two rows).
    """
    usage_path = Path(run.run_dir) / "usage.jsonl"
    count = 0
    try:
        with usage_path.open(encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict) and record.get("scope") == "worker_attempt":
                    count += 1
    except OSError:
        return 0
    return count


def _record_run_usage(run, root, strategy: str) -> None:
    """C-T07: one usage record per run finalization (observed facts only).

    F-R05a: finalization NEVER charges workers again — each worker already
    reserved its CLI/logical quota before launch, and the shared ledger is the
    authority. This function only reads that ledger, reports whether a cap was
    reached, and records the observed CLI count — except when every observed
    launch already has its own per-attempt record (CR-002): then a finalize
    row would duplicate the identical ``cli_invocations`` total, so no second
    record is written.
    """
    try:
        from .runtime.usage import record_usage
        from .strategy.budget import strategy_ledger

        # R09 I1: the SAME run-scoped shared ledger as the Deep chain — worker
        # reservations must land in the book the review stage reads.
        ledger = strategy_ledger(
            strategy, run_config_for_ledger(run),
            ledger_path=run.run_dir / "budget-ledger.json",
            run_stream=run.run_dir / "events.jsonl",
            plan_metadata={"run_id": run.manifest["run_id"], "strategy": strategy},
        )
        observed_calls = _observed_cli_invocations(run)
        # Finalization does not charge; it still records that the OBSERVED
        # launch count reached/exceeded the plan (no silent overrun).
        if observed_calls >= ledger.planned_logical_calls or observed_calls > ledger.hard_cap:
            ledger.mark_reached("logical_stage_calls")
        if ledger.budget_reached("logical_stage_calls"):
            from .runtime.events import append as append_event

            append_event(
                run.run_dir / "events.jsonl",
                "STRATEGY_BUDGET_REACHED",
                {"strategy": strategy, "metric": "logical_stage_calls", "cap": ledger.hard_cap},
                idempotency_key=f"budget:{run.manifest['run_id']}:{strategy}:logical_stage_calls:{ledger.hard_cap}",
                stream_id=run.manifest["run_id"],
                run_id=run.manifest["run_id"],
            )
        if observed_calls > 0 and _worker_attempt_usage_records(run) >= observed_calls:
            # CR-002: each launch already has its per-attempt usage row; a
            # finalize row would repeat the same cli_invocations total.
            return
        record_usage(
            run.run_dir,
            run_id=run.manifest["run_id"],
            strategy=strategy,
            scope="run",
            attempt_id="finalize",
            cli_invocations=observed_calls,
            duration_seconds=None,
            concurrency=run.manifest.get("config", {}).get("max_concurrency"),
        )
    except Exception:
        # Usage accounting must never fail a run; the absence is itself visible
        # as a missing usage record in the audit.
        return


def _team_integration_gate(run, quorum: dict) -> bool:
    """Team runs stop at AWAITING_INTEGRATION until an operator records the
    integration decision (manifest['team_integration_ok']); heterogeneous
    subtasks are never auto-judged. Returns True when the caller must stop."""
    if run.manifest.get("strategy") != "team":
        return False
    if run.manifest.get("team_integration_ok") is not None:
        return False
    from .runtime import lifecycle

    lifecycle.append_run_event(
        run,
        "TEAM_INTEGRATION_PENDING",
        {"valid_count": quorum.get("valid_count"), "reason": "team subtasks await operator integration"},
        key=f"team-integration-pending:{run.manifest['run_id']}",
    )
    run.manifest["awaiting_integration"] = True
    run.save_manifest()
    _set_run_state(run, "AWAITING_INTEGRATION", reason="team_integration_pending")
    return True
