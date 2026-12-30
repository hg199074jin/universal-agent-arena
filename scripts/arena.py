#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# stdout/stderr are a machine-readable contract (JSON, stable keys). On a
# Chinese-locale Windows a piped stdout defaults to cp936, so a non-ASCII
# character (e.g. the em dash in a refusal message) reaches consumers as GBK
# and breaks any UTF-8 reader. Pin UTF-8 regardless of locale.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):  # pragma: no cover - non-TextIOWrapper
        pass

from arena.config import ConfigError, resolve_config
from arena.preflight import PreflightError, run_model_preflight
from arena.runner import RunRecoveryError, cancel_run, run_existing, start_run, status_run, wait_run
from arena.version import __version__


def _validate_run_id(run_id: str) -> str:
    """CR-009: every CLI run_id is a path segment under <root>/runs.

    Validation uses the catalog's strict rule and is repeated here so no
    handler can build a path from an unvalidated segment.
    """
    from arena.storage.catalog import RegistrationError, validate_run_id as _validate

    try:
        return _validate(run_id)
    except RegistrationError as exc:
        raise RunRecoveryError(str(exc)) from exc


def _run_dir(args) -> Path:
    """The validated <root>/runs/<run_id> directory for a CLI handler."""
    root = Path(args.root)
    run_id = _validate_run_id(args.run_id)
    run_dir = (root / "runs" / run_id).resolve()
    if not run_dir.is_relative_to((root / "runs").resolve()):
        raise RunRecoveryError(f"run path escapes the runs root: {run_id!r}")
    return run_dir


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arena", description="Universal Agent Arena local runner")
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start", help="Create a run and start the local runner")
    start.add_argument("--task", required=True)
    start.add_argument("--input", required=True)
    start.add_argument("--config")
    # CR-013: defaults are None — a config file's workspace_type/review_depth/
    # strategy must survive `arena start` without repeating flags; an explicit
    # flag overrides the config, absence never overwrites it.
    start.add_argument("--workspace-type", choices=["Document", "Build"], default=None)
    start.add_argument("--review-depth", choices=["Standard", "Deep"], default=None)
    start.add_argument("--strategy", choices=["direct", "review", "race", "debate", "team", "hybrid"], default=None)
    start.add_argument("--plan-hash", default=None)
    start.add_argument("--pack", default=None, help="task pack <id>[@<version>]")
    start.add_argument("--quick", action="store_true")
    start.add_argument("--rotation", type=int, default=0)
    start.add_argument("--allow-dirty", action="store_true")
    start.add_argument("--root", default=".")

    status = subparsers.add_parser("status", help="Read anonymous public status")
    status.add_argument("run_id")
    status.add_argument("--root", default=".")

    wait = subparsers.add_parser("wait", help="Wait for worker completion without cancelling")
    wait.add_argument("run_id")
    wait.add_argument("--timeout", type=int, default=900)
    wait.add_argument("--root", default=".")

    cancel = subparsers.add_parser("cancel", help="Cancel this run (or one anonymous slot with --slot)")
    cancel.add_argument("run_id")
    cancel.add_argument("--slot")
    cancel.add_argument("--root", default=".")

    reveal = subparsers.add_parser("reveal", help="Reveal identities after verdict freeze")
    reveal.add_argument("run_id")
    reveal.add_argument("--root", default=".")

    preflight = subparsers.add_parser("preflight", help="Check (or explicitly repair) CLI default model settings")
    preflight.add_argument("--config")
    preflight.add_argument("--repair", action="store_true", help="Authorize persistent repair of matching keys")
    preflight.add_argument("--root", default=".")

    verify = subparsers.add_parser("verify", help="Re-check evidence (legacy slot/finding or BA anchor/claim)")
    verify.add_argument("run_id")
    verify.add_argument("--slot")
    verify.add_argument("--finding")
    verify.add_argument("--anchor")
    verify.add_argument("--claim")
    verify.add_argument("--excerpt")
    verify.add_argument("--root", default=".")

    freeze = subparsers.add_parser("freeze", help="Freeze verdict and scorecard before reveal")
    freeze.add_argument("run_id")
    freeze.add_argument("--verdict", required=True)
    freeze.add_argument("--scorecard", required=True)
    freeze.add_argument("--root", default=".")

    apply_parser = subparsers.add_parser("apply", help="Build apply: plan/preview/approve/apply/verify")
    apply_parser.add_argument("run_id")
    apply_parser.add_argument("--repo", required=True)
    apply_parser.add_argument("--mode", choices=["plan", "preview", "approve", "apply", "verify"], required=True)
    apply_parser.add_argument("--files", nargs="*", default=[])
    apply_parser.add_argument("--delete", nargs="*", default=[], help="paths the approved plan deletes")
    apply_parser.add_argument("--patch", nargs="*", default=[], help="path=content patch pairs for --mode plan")
    apply_parser.add_argument(
        "--operator-plan",
        action="store_true",
        help="explicit operator-authored plan source (not a frozen Build winner)",
    )
    apply_parser.add_argument("--reason", default="operator approval")
    apply_parser.add_argument("--root", default=".")

    deliver = subparsers.add_parser("deliver", help="Plan/preview or execute a delivery version")
    deliver.add_argument("run_id")
    deliver.add_argument("--mode", choices=["plan", "preview", "execute"], required=True)
    deliver.add_argument("--delivery-strategy", choices=["winner", "fusion"], default=None)
    deliver.add_argument("--delivery-id", default=None)
    deliver.add_argument("--root", default=".")

    decision = subparsers.add_parser("decision", help="Record one operator decision (append-only)")
    decision.add_argument("run_id")
    decision.add_argument("--claim", required=True)
    decision.add_argument("--decision-type", required=True, choices=["accept", "reject", "amend", "override"])
    decision.add_argument("--reason", required=True)
    decision.add_argument("--base-version", type=int, default=None)
    decision.add_argument(
        "--snapshot-sha256",
        default=None,
        help="the ClaimSnapshot hash you reviewed (refuses a stale-view decision)",
    )
    decision.add_argument("--root", default=".")

    plan_parser = subparsers.add_parser("plan", help="Preview the frozen execution plan (same hash CLI/Web/Skill)")
    plan_parser.add_argument("--task", required=True)
    plan_parser.add_argument("--input", required=True)
    plan_parser.add_argument("--strategy", default="race")
    plan_parser.add_argument("--review-depth", choices=["Standard", "Deep"], default="Standard")
    plan_parser.add_argument("--workspace-type", choices=["Document", "Build"], default="Document")
    plan_parser.add_argument("--pack", default=None)
    plan_parser.add_argument("--root", default=".")

    packs_parser = subparsers.add_parser("packs", help="List built-in task packs")
    packs_parser.add_argument("--root", default=".")

    escalate_parser = subparsers.add_parser("escalate", help="Record a versioned run escalation")
    escalate_parser.add_argument("run_id")
    escalate_parser.add_argument("--reason", required=True)
    escalate_parser.add_argument("--trigger", choices=["major_dispute", "insufficient_coverage", "deterministic_failure", "not_acceptance"], default="major_dispute")
    escalate_parser.add_argument("--root", default=".")

    tracks_parser = subparsers.add_parser("tracks", help="List frozen tracks (read-only)")
    tracks_parser.add_argument("--root", default=".")
    history_parser = subparsers.add_parser("history", help="Export a de-identified cohort report")
    history_parser.add_argument("--cohort", required=True, choices=["production", "track"])
    history_parser.add_argument("--out", default=None)
    history_parser.add_argument("--root", default=".")
    history_parser.add_argument("--oracle-points", default=None,
                               help="frozen oracle point set (comma-separated); when omitted it is resolved from confirmed golden cases (recall honestly N/A when none exist)")
    report_parser = subparsers.add_parser(
        "report", help="Sanitized report (same aggregation entry as history and Web)",
    )
    report_sub = report_parser.add_subparsers(dest="report_command", required=True)
    report_export = report_sub.add_parser(
        "export", help="Write the de-identified cohort report",
    )
    report_export.add_argument("--cohort", required=True, choices=["production", "track"])
    report_export.add_argument("--out", default=None)
    report_export.add_argument("--root", default=".")
    compare_parser = subparsers.add_parser(
        "compare", help="Run the synthetic three-arm comparison (V1 baseline / V3 direct / V3 hybrid)",
    )
    compare_sub = compare_parser.add_subparsers(dest="compare_command", required=True)
    compare_run = compare_sub.add_parser(
        "run", help="Execute every arm in its own root, score the frozen oracle, write one report",
    )
    compare_run.add_argument("--spec", required=True, help="comparison spec JSON")
    compare_run.add_argument("--root", required=True, help="base dir for arm roots, scoring and the report")
    compare_run.add_argument("--v1-root", default=None, help="existing V1 worktree at the spec's full SHA")
    compare_run.add_argument(
        "--v1-worktree", default=None,
        help="create a detached worktree of the spec's v1_sha at this path (never modifies the baseline)",
    )
    compare_run.add_argument("--json", action="store_true", help="print the full comparison report")
    compare_import = compare_sub.add_parser(
        "import",
        help="Bind already-frozen real three-arm runs (human import; never launches models)",
    )
    compare_import.add_argument("--spec", required=True, help="comparison spec JSON (synthetic:false)")
    compare_import.add_argument("--arms", required=True,
                                help="JSON map arm name -> {run_dir, identity}")
    compare_import.add_argument("--root", required=True,
                                help="base dir for the scoring root and report")
    compare_import.add_argument("--json", action="store_true", help="print the full comparison report")
    eval_parser = subparsers.add_parser(
        "evaluation",
        help="Declare one evaluation COMPLETE (the only source of completeness)",
    )
    eval_parser.add_argument("--cohort", required=True, choices=["production", "track"])
    eval_parser.add_argument("--track-id", default=None)
    eval_parser.add_argument("--track-version", default=None)
    eval_parser.add_argument("--trial-id", default=None)
    eval_parser.add_argument("--arm", default=None)
    eval_parser.add_argument("--case-id", default=None)
    eval_parser.add_argument("--case-version", default=None)
    eval_parser.add_argument("--oracle-version", default=None)
    eval_parser.add_argument("--run-id", default=None)
    eval_parser.add_argument("--attempt-id", default=None)
    eval_parser.add_argument("--candidate-id", default=None)
    eval_parser.add_argument("--rule-hash", default=None)
    eval_parser.add_argument("--oracle-points", required=True,
                             help="the frozen oracle set this evaluation was completed against (comma-separated)")
    eval_parser.add_argument("--reviewed-points", default=None,
                             help="oracle points actually reviewed; defaults to the confirmed points")
    eval_parser.add_argument("--confirmed-points", default=None, help="confirmed true-positive points")
    eval_parser.add_argument("--confirmed-false-claims", default=None,
                             help="confirmed false-claim ids (the FP units)")
    eval_parser.add_argument("--expected-claims", default=None)
    eval_parser.add_argument("--reviewed-claims", default=None)
    eval_parser.add_argument("--pending", default=None, help="ids still awaiting review (blocks completion)")
    eval_parser.add_argument("--actor", required=True)
    eval_parser.add_argument("--channel", required=True)
    eval_parser.add_argument("--reason", required=True)
    eval_parser.add_argument("--synthetic", action="store_true",
                             help="mark a synthetic fixture oracle (never counted as a real result)")
    eval_parser.add_argument("--root", default=".")
    backup_parser = subparsers.add_parser("backup", help="Back up and restore the authoritative benchmark streams")
    backup_parser.add_argument("--backup-dir", required=True)
    backup_parser.add_argument("--root", default=".")
    backup_parser.add_argument("--restore", action="store_true", help="Restore from --backup-dir instead of backing up")

    golden_parser = subparsers.add_parser("golden", help="Golden-case lifecycle (propose/approve/show/tombstone)")
    golden_parser.add_argument("--root", default=".")
    golden_sub = golden_parser.add_subparsers(dest="golden_command", required=True)
    golden_propose = golden_sub.add_parser("propose", help="Propose a golden case (pending)")
    golden_propose.add_argument("--case-id", required=True)
    golden_propose.add_argument("--version", required=True)
    golden_propose.add_argument("--input-hash", required=True)
    golden_propose.add_argument("--oracle-version", required=True)
    golden_propose.add_argument("--split", required=True, choices=["dev", "holdout", "cross_project"])
    golden_propose.add_argument("--claim", required=True)
    golden_propose.add_argument("--project-id", default=None)
    golden_propose.add_argument("--task-family", default=None)
    golden_propose.add_argument("--near-duplicate-key", default=None)
    golden_propose.add_argument("--provenance-source", default=None, help="provenance source tag")
    golden_approve = golden_sub.add_parser("approve", help="Human-confirm a proposed golden case (TTY only)")
    golden_approve.add_argument("--case-id", required=True)
    golden_approve.add_argument("--version", required=True)
    golden_approve.add_argument("--redaction-confirmed", action="store_true", required=True)
    golden_approve.add_argument("--authorization-ref", required=True)
    golden_approve.add_argument("--reason", required=True)
    golden_approve.add_argument("--oracle-reviewed-hash", required=True)
    golden_show = golden_sub.add_parser("show", help="Show a golden case (pending or confirmed; tombstoned refused)")
    golden_show.add_argument("--case-id", required=True)
    golden_show.add_argument("--version", default=None)
    golden_parser_tombstone = golden_sub.add_parser("tombstone", help="Tombstone a golden case (authorization + reason)")
    golden_parser_tombstone.add_argument("--case-id", required=True)
    golden_parser_tombstone.add_argument("--version", required=True)
    golden_parser_tombstone.add_argument("--authorization-ref", required=True)
    golden_parser_tombstone.add_argument("--reason", required=True)

    integrate_parser = subparsers.add_parser("integrate", help="Record the operator integration decision for a team run")
    integrate_parser.add_argument("run_id")
    integrate_parser.add_argument("--decision", choices=["accept", "reject"], required=True)
    integrate_parser.add_argument("--reason", required=True)
    integrate_parser.add_argument("--root", default=".")

    internal = subparsers.add_parser("_run", help=argparse.SUPPRESS)
    internal.add_argument("run_id")
    internal.add_argument("--root", default=".")

    doctor = subparsers.add_parser("doctor", help="Read-only diagnostics; explicit index rebuild/recovery/handles")
    doctor.add_argument("--root", default=".")
    doctor.add_argument("--rebuild-index", action="store_true")
    doctor.add_argument("--recover-run")
    doctor.add_argument("--scan-leftovers", action="store_true", help="Read-only attempt lease/orphan/intent scan")
    doctor.add_argument("--register-input")
    doctor.add_argument("--register-config")
    doctor.add_argument("--revoke-handle")
    doctor.add_argument("--list-handles", action="store_true")
    doctor.add_argument("--label")

    replay = subparsers.add_parser("replay", help="Re-run one anonymous slot as a new attempt")
    replay.add_argument("run_id")
    replay.add_argument("--slot", required=True)
    replay.add_argument("--root", default=".")
    replay.add_argument("--effort", dest="effort_override")
    replay.add_argument("--reason-code")
    replay.add_argument("--authorization-ref")
    replay.add_argument("--evidence")

    web = subparsers.add_parser("web", help="Start the local loopback Web workbench")
    web.add_argument("--root", default=".")
    web.add_argument("--host", default="127.0.0.1")
    web.add_argument("--port", type=int, default=0)
    web.add_argument("--run", default=None, help="pre-grant this CLI run to the first Web session (ADR-R01 scoped grant)")
    return parser


def _read_json_file(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def _frozen_build_binding(run_dir: Path, repo: Path) -> dict:
    """Load the FROZEN winner binding and prove it matches its event hash.

    RC04: a plan must never be built from an unverified, hand-editable
    ``winner-binding.json``. The VERDICT_FROZEN event carries the binding hash;
    a file whose bytes no longer match is refused.
    """
    manifest = _read_json_file(run_dir / "manifest.json")
    if not isinstance(manifest, dict):
        raise ValueError("no registered Build run manifest; use --operator-plan for an explicit operator source")
    if manifest.get("workspace_type") != "Build":
        raise ValueError("apply is only available for Build runs")
    if manifest.get("run_state") not in {"COMPLETED", "DELIVERED"} or manifest.get("blind_state") != "REVEALED":
        raise ValueError("apply requires a revealed terminal Build run")
    source_root = manifest.get("source_root")
    if not source_root:
        raise ValueError("run has no registered source repository")
    binding_path = run_dir / "apply" / "winner-binding.json"
    binding = _read_json_file(binding_path)
    if not isinstance(binding, dict):
        raise ValueError("no frozen winner binding exists for this run")
    registered = Path(str(source_root)).resolve()
    target = Path(repo).resolve()
    if registered != target:
        # S14 isolated target: allow a faithful clone at the frozen base only.
        base = str(binding.get("base_head") or "")
        import subprocess

        src_tree = subprocess.run(
            ["git", "-C", str(registered), "rev-parse", f"{base}^{{tree}}"],
            capture_output=True, text=True, check=False,
        )
        dst_tree = subprocess.run(
            ["git", "-C", str(target), "rev-parse", "HEAD^{tree}"],
            capture_output=True, text=True, check=False,
        )
        if (
            src_tree.returncode != 0
            or dst_tree.returncode != 0
            or src_tree.stdout.strip() != dst_tree.stdout.strip()
        ):
            raise ValueError(
                "plan repo is neither the registered source repository nor a faithful "
                "clone at the frozen base HEAD"
            )
    binding_sha256 = hashlib.sha256(binding_path.read_bytes()).hexdigest()
    from arena.runtime.events import replay

    frozen = None
    events_path = run_dir / "events.jsonl"
    if events_path.exists():
        for record in replay(events_path):
            if record.event.get("kind") != "VERDICT_FROZEN":
                continue
            apply_binding = (record.event.get("payload") or {}).get("apply_binding") or {}
            if apply_binding.get("status") == "written":
                frozen = {
                    **apply_binding,
                    "verdict_hash": (record.event.get("payload") or {}).get("verdict_hash"),
                }
    if frozen is None:
        raise ValueError("the run has no frozen apply binding event")
    if frozen.get("binding_sha256") != binding_sha256:
        raise ValueError("winner-binding.json does not match its frozen event hash")
    if binding.get("base_head") != frozen.get("base_head"):
        raise ValueError("winner binding base head differs from the frozen event")
    return {
        "binding": binding,
        "binding_sha256": binding_sha256,
        "verdict_hash": frozen.get("verdict_hash"),
        "winning_worker": frozen.get("winning_worker"),
        "winning_slot": frozen.get("winning_slot"),
    }


def _acceptance_argv(run_dir: Path) -> list[str] | None:
    manifest = _read_json_file(run_dir / "manifest.json") or {}
    config = manifest.get("config") or {}
    argv = config.get("acceptance_argv")
    if isinstance(argv, list) and argv and all(isinstance(item, str) and item for item in argv):
        return list(argv)
    return None


def _emit_apply_event(run_dir: Path, kind: str, payload: dict, key: str) -> None:
    from arena.runtime.events import append

    append(
        Path(run_dir) / "events.jsonl",
        kind,
        payload,
        idempotency_key=key,
        stream_id=Path(run_dir).name,
        run_id=Path(run_dir).name,
    )


def apply_start_overrides(config, args) -> str:
    """CR-013: an explicit CLI flag overrides the resolved config; absence
    never overwrites it.

    With sentinel argparse defaults ("Standard"/"race"/"Document") a config
    that set debate/Deep/Build was silently clobbered unless every flag was
    repeated. Returns the EFFECTIVE workspace_type for this start.
    """
    if getattr(args, "review_depth", None) is not None:
        config.review_depth = args.review_depth
    if getattr(args, "strategy", None) is not None:
        config.strategy = args.strategy
    workspace_type = getattr(args, "workspace_type", None) or config.workspace_type
    return workspace_type


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "start":
        try:
            resolved = resolve_config(args.config, root=args.root)
        except (ConfigError, PreflightError) as exc:
            # CR-026: a bad config file is an operator-facing outcome, not a
            # traceback — same {"error": …}/exit 2 contract as every other
            # start failure.
            print(json.dumps({"error": "CONFIG_INVALID", "detail": str(exc)}, ensure_ascii=False))
            return 2
        config = resolved.config
        # Phase C: CLI overrides land on the resolved config BEFORE start_run
        # validates it (a debate config + --review-depth Deep must start).
        # CR-013: absent flags keep the config's own values.
        workspace_type = apply_start_overrides(config, args)
        preflight_report = None
        if config.model_expectations:
            try:
                preflight_report = run_model_preflight(config)
            except PreflightError as exc:
                print(json.dumps({"error": str(exc), "model_preflight": exc.report}, ensure_ascii=False))
                return 2
        pack_ref = args.pack
        pack_hash = None
        if pack_ref:
            import arena.strategy.taskpacks as _packs

            try:
                pack_hash = _packs.resolve_pack(args.root, pack_ref)[1]["pack_hash"]
            except _packs.PackInjectionError as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
                return 2
        if args.plan_hash:
            # Frozen-plan reuse must bind the SAME task/input/parameters.
            import arena.strategy.planner as _planner
            import arena.workspaces as _workspaces

            try:
                expected = _planner.build_execution_plan(
                    task_text=Path(args.task).read_text(encoding="utf-8"),
                    input_hash=_workspaces.content_input_hash(Path(args.input), workspace_type=workspace_type),
                    workspace_type=workspace_type,
                    race_type=config.race_type,
                    review_depth=config.review_depth,
                    strategy=config.strategy,
                    permissions={},
                    limits={},
                    risk=None,
                    pack_ref=pack_ref,
                    pack_hash=pack_hash,
                    strategy_budget=getattr(config, "strategy_budget", {}),
                )
            except _planner.PlanError as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
                return 2
            if expected["plan_hash"] != args.plan_hash:
                print(json.dumps({"error": "PLAN_MISMATCH", "detail": "plan_hash does not match the requested task/input/parameters"}, ensure_ascii=False))
                return 2
        try:
            run_id = start_run(
                args.root,
                args.task,
                args.input,
                config=config,
                workspace_type=workspace_type,
                review_depth=config.review_depth,
                quick=args.quick,
                rotation=args.rotation,
                allow_dirty=args.allow_dirty,
                preflight_report=preflight_report,
                config_source={"source": resolved.source, "path": resolved.path},
                pack_ref=pack_ref,
            )
        except (ConfigError, PreflightError) as exc:
            # An illegal strategy/depth combination (or a refused preflight) is
            # actionable, not a traceback: exit 2 with the frozen-compatibility reason.
            print(json.dumps({"error": "CONFIG_INVALID", "detail": str(exc)}, ensure_ascii=False))
            return 2
        result = {"run_id": run_id, "status": status_run(args.root, run_id)}
        if preflight_report:
            result["model_preflight"] = preflight_report
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "status":
        print(json.dumps(status_run(args.root, args.run_id), ensure_ascii=False))
        return 0
    if args.command == "wait":
        print(json.dumps(wait_run(args.root, args.run_id, args.timeout), ensure_ascii=False))
        return 0
    if args.command == "cancel":
        from arena.runner import SlotError, cancel_slot

        try:
            if args.slot:
                print(json.dumps(cancel_slot(args.root, args.run_id, args.slot), ensure_ascii=False))
            else:
                print(json.dumps(cancel_run(args.root, args.run_id), ensure_ascii=False))
        except SlotError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        return 0
    if args.command == "replay":
        from arena.runner import SlotError, replay_slot

        try:
            context = None
            if args.effort_override:
                context = {
                    "reason_code": args.reason_code,
                    "authorization_ref": args.authorization_ref,
                    "evidence": args.evidence,
                }
            print(json.dumps(replay_slot(
                args.root,
                args.run_id,
                args.slot,
                effort_override=args.effort_override,
                downgrade_context=context,
            ), ensure_ascii=False))
        except SlotError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        return 0
    if args.command == "doctor":
        from arena.runtime import recovery
        from arena.storage import projection
        from arena.web import handles

        runs_root = Path(args.root).resolve() / "runs"
        db_path = runs_root / "index.db"
        payload: dict = {}
        try:
            if args.register_input:
                payload["registered"] = handles.register_handle(
                    Path(args.root).resolve(), args.register_input, kind="input", label=args.label
                )
            if args.register_config:
                payload["registered_config"] = handles.register_handle(
                    Path(args.root).resolve(), args.register_config, kind="config", label=args.label
                )
            if args.revoke_handle:
                payload["revoked"] = handles.revoke_handle(Path(args.root).resolve(), args.revoke_handle)
            if args.list_handles:
                payload["handles"] = [
                    {"handle": item["handle"], "kind": item["kind"], "label": item.get("label")}
                    for item in handles.list_handles(Path(args.root).resolve())
                ]
            if args.recover_run:
                _validate_run_id(args.recover_run)
                payload["recovery"] = recovery.recover_run(runs_root, args.recover_run)
            if args.rebuild_index:
                payload["rebuild"] = projection.rebuild_index(runs_root, db_path)
            if args.scan_leftovers:
                payload.update(recovery.scan_leftovers(runs_root))
            else:
                payload.update(recovery.scan_runs(runs_root))
            payload["catalog"] = recovery.verify_catalog_readable(runs_root)
            payload["index_state"] = projection.index_state(db_path)
        except Exception as exc:
            payload["error"] = str(exc)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 2
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.command == "web":
        from arena.web.app import create_server, issue_startup_url

        try:
            server = create_server(args.root, args.host, args.port, scoped_run=args.run)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps({"url": issue_startup_url(server), "host": args.host}, ensure_ascii=False), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.shutdown()
            server.server_close()
        return 0
    if args.command == "_run":
        try:
            run_existing(args.root, args.run_id)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        return 0
    if args.command == "preflight":
        from arena.preflight import preflight_passed, run_contract_preflight

        resolved = resolve_config(args.config, root=args.root)
        config = resolved.config
        try:
            contract_report = run_contract_preflight(config)
            report = run_model_preflight(config, repair=args.repair)
            report = {**contract_report, **report}
        except PreflightError as exc:
            print(json.dumps(exc.report, ensure_ascii=False, indent=2))
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if preflight_passed(report) else 2
    if args.command == "reveal":
        from arena.judge_packet import reveal
        try:
            _validate_run_id(args.run_id)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps(reveal(args.root, args.run_id), ensure_ascii=False))
        return 0
    if args.command == "verify":
        if args.anchor or args.claim:
            from arena.evidence.checks import check_accuracy, check_existence, record_check, resolve_evidence_root

            try:
                run_dir = _run_dir(args)
            except RunRecoveryError as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
                return 2
            anchors_path = run_dir / "evidence" / "anchors.json"
            if not anchors_path.exists():
                print(json.dumps({"error": "no frozen evidence snapshot for this run"}))
                return 2
            anchors = json.loads(anchors_path.read_text(encoding="utf-8"))
            anchor_id = args.anchor
            if args.claim:
                from arena.delivery.version import RunContext

                context = RunContext(run_dir)
                decision = None
                for item in context.load_decisions():
                    if item.get("claim_id") == args.claim:
                        decision = item
                if decision is None:
                    print(json.dumps({"error": f"no decision recorded for claim {args.claim}"}))
                    return 2
                anchor_id = next(
                    (candidate for candidate in (decision.get("source_hashes") or []) if candidate in anchors),
                    None,
                )
                if anchor_id is None:
                    print(json.dumps({"error": "decision carries no anchor to re-check"}))
                    return 2
            anchor = anchors.get(str(anchor_id))
            if anchor is None:
                print(json.dumps({"error": f"anchor not found: {anchor_id}"}))
                return 2
            relative_path = anchor.get("locator_payload", {}).get("path", "")
            source_root = resolve_evidence_root(run_dir, relative_path)
            results = [
                check_existence(
                    anchor_id=str(anchor_id),
                    relative_path=relative_path,
                    source_hash=anchor.get("source_hash"),
                    root=source_root,
                )
            ]
            if args.excerpt:
                results.append(
                    check_accuracy(
                        claim_id=args.claim or str(anchor_id),
                        excerpt=args.excerpt,
                        content_hash=anchor.get("content_hash"),
                        text=str(anchor.get("excerpt_or_value") or ""),
                        locator_payload=anchor.get("locator_payload", {}),
                    )
                )
            for check in results:
                record_check(run_dir, check)
            print(json.dumps({"results": results}, ensure_ascii=False))
            return 0
        if not args.slot or not args.finding:
            print(json.dumps({"error": "verify requires --slot/--finding or --anchor/--claim"}))
            return 2
        from arena.judge_packet import verify_evidence
        try:
            _validate_run_id(args.run_id)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps(verify_evidence(args.root, args.run_id, args.slot, args.finding), ensure_ascii=False))
        return 0
    if args.command == "deliver":
        from arena.delivery.synthesis import assemble_delivery, build_delivery, resolve_delivery_strategy
        from arena.delivery.version import RunContext, delivery_version_record, validate_delivery_id

        try:
            validate_delivery_id(args.delivery_id or args.run_id)
        except RuntimeError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2

        try:
            run_dir = _run_dir(args)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        context = RunContext(run_dir)
        try:
            strategy = resolve_delivery_strategy(run_dir, args.delivery_strategy)
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        if args.mode in {"plan", "preview"}:
            # Same assembler as execute: a real preview of the body, resolved
            # evidence and validation — never a decisions-file sketch. No
            # version is allocated.
            try:
                doc, markdown, validation = assemble_delivery(
                    context,
                    delivery_id=args.delivery_id or args.run_id,
                    delivery_strategy=strategy,
                )
            except RuntimeError as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
                return 2
            print(
                json.dumps(
                    {
                        "mode": args.mode,
                        "delivery_strategy": strategy,
                        "body_claims": doc.get("body_claims") or [],
                        "unresolved_claims": doc.get("unresolved_claims") or [],
                        "strategy_report": doc.get("strategy_report"),
                        "validation": validation,
                        "markdown": markdown,
                        "snapshot_sha256": doc.get("snapshot_sha256"),
                        "note": "plan/preview does not create a delivery version",
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        try:
            doc = build_delivery(
                context,
                delivery_id=args.delivery_id or args.run_id,
                delivery_strategy=strategy,
            )
        except RuntimeError as exc:
            # A refused delivery (no frozen winner, a scorecard that matches no
            # candidate, a validation failure) is an operator-facing outcome:
            # report it as the same {"error": …}/exit 2 every neighbouring
            # command uses, not as a traceback.
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        record = delivery_version_record(
            context, delivery_id=doc["delivery_id"], version=doc["version"],
        ) or {}
        print(
            json.dumps(
                {
                    "delivery_id": doc["delivery_id"],
                    "version": doc["version"],
                    "state": doc.get("state") or record.get("state"),
                    "artifact_hashes": record.get("artifact_hashes") or {},
                    "validation": doc.get("validation") or record.get("validation"),
                    # The written vN.json IS the artifact validation signed off.
                    "preview_ref": f"runs/{args.run_id}/deliveries/{doc['delivery_id']}/v{doc['version']}.json",
                },
                ensure_ascii=False,
            )
        )
        return 0
    if args.command == "plan":
        import arena.config as _cfg
        from arena.strategy.planner import PlanError, build_execution_plan
        from arena.workspaces import content_input_hash

        resolved = _cfg.resolve_config(None, root=args.root)
        config = resolved.config
        task_text = Path(args.task).read_text(encoding="utf-8")
        input_hash = content_input_hash(Path(args.input), workspace_type=args.workspace_type)
        pack_hash = None
        if args.pack:
            # S20: the plan must cite the exact pack hash the run will inject.
            from arena.strategy.taskpacks import PackInjectionError, pack_hash_for_ref

            try:
                pack_hash = pack_hash_for_ref(args.root, args.pack)
            except PackInjectionError as exc:
                print(json.dumps({"error": str(exc)}, ensure_ascii=False))
                return 2
        try:
            plan = build_execution_plan(
                task_text=task_text,
                input_hash=input_hash,
                workspace_type=args.workspace_type,
                race_type=config.race_type,
                review_depth=args.review_depth,
                strategy=args.strategy,
                permissions={},
                limits={},
                risk=None,
                pack_ref=args.pack,
                pack_hash=pack_hash,
                strategy_budget=getattr(config, "strategy_budget", {}),
            )
        except PlanError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps({"plan_hash": plan["plan_hash"], "policy_hash": plan["policy_hash"], "strategy": plan["strategy"], "pack_hash": plan.get("pack_hash")}, ensure_ascii=False))
        return 0

    if args.command == "packs":
        from arena.taskpacks.loader import compute_pack_hash

        def _collect_packs(base: Path, seen: set[tuple[str, str, str]]) -> list[dict]:
            # CR-023: skip non-directory entries and dotfiles (e.g.
            # .import-tokens/, events.jsonl, .staging-*) so runtime pack roots
            # never crash or pollute the listing.
            rows = []
            if not base.is_dir():
                return rows
            for pack_dir in sorted(base.iterdir()):
                if not pack_dir.is_dir() or pack_dir.name.startswith("."):
                    continue
                for version_dir in sorted(pack_dir.iterdir()):
                    if not version_dir.is_dir() or version_dir.name.startswith("."):
                        continue
                    doc_path = version_dir / "pack.yaml"
                    if not doc_path.is_file():
                        continue
                    try:
                        doc = json.loads(doc_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    key = (str(doc.get("id")), str(doc.get("version")), str(version_dir))
                    if key in seen:
                        continue
                    seen.add(key)
                    rows.append({
                        "pack_id": doc.get("id"),
                        "version": doc.get("version"),
                        "pack_hash": compute_pack_hash(version_dir),
                    })
            return rows

        repo_root = Path(__file__).resolve().parents[1]
        seen: set[tuple[str, str, str]] = set()
        packs = _collect_packs(repo_root / "packs", seen)
        # CR-023: also list runtime packs registered under <root>/packs.
        packs += _collect_packs(Path(args.root) / "packs", seen)
        print(json.dumps({"packs": packs}, ensure_ascii=False))
        return 0

    if args.command == "escalate":
        from arena.strategy.escalation import EscalationError, record_escalation

        try:
            run_dir = _run_dir(args)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        manifest_path = run_dir / "manifest.json"
        manifest = {}
        if manifest_path.exists():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                manifest = {}
        try:
            record = record_escalation(
                run_dir,
                run_id=args.run_id,
                reason=args.reason,
                trigger=args.trigger,
                run_state=manifest.get("run_state"),
                runs_root=Path(args.root) / "runs",
            )
        except EscalationError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps({"version": record["version"], "trigger": record["trigger"]}, ensure_ascii=False))
        return 0

    if args.command == "tracks":
        import arena.benchmark.track as _track

        root = Path(args.root)
        base = root / "benchmark" / "tracks"
        tracks = []
        if base.exists():
            for track_path in sorted(base.glob("*/*/track.json")):
                doc = json.loads(track_path.read_text(encoding="utf-8"))
                tracks.append({"track_id": doc["track_id"], "version": doc["version"],
                              "cases": len(doc["case_refs"]), "track_hash": doc["track_hash"]})
        print(json.dumps({"tracks": tracks}, ensure_ascii=False))
        return 0

    if args.command == "evaluation":
        import arena.benchmark.mappings as _mappings

        def _list(value):
            return [item.strip() for item in (value or "").split(",") if item.strip()]

        try:
            completion = _mappings.complete_evaluation(
                Path(args.root),
                key=_mappings.evaluation_key(
                    cohort=args.cohort,
                    track_id=args.track_id,
                    track_version=args.track_version,
                    trial_id=args.trial_id,
                    arm=args.arm,
                    case_id=args.case_id,
                    case_version=args.case_version,
                    oracle_version=args.oracle_version,
                    run_id=args.run_id,
                    attempt_id=args.attempt_id,
                    candidate_id=args.candidate_id,
                    rule_hash=args.rule_hash,
                ),
                oracle_points=_list(args.oracle_points),
                reviewed_point_ids=_list(args.reviewed_points) or None,
                confirmed_point_ids=_list(args.confirmed_points),
                confirmed_false_claim_ids=_list(args.confirmed_false_claims),
                expected_claim_ids=_list(args.expected_claims),
                reviewed_claim_ids=_list(args.reviewed_claims),
                pending_ids=_list(args.pending),
                actor=args.actor,
                channel=args.channel,
                reason=args.reason,
                synthetic=args.synthetic,
            )
        except _mappings.MappingError as exc:
            # A refused completion is an operator-facing outcome, not a crash.
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(
            json.dumps(
                {
                    "evaluation_key_hash": completion["evaluation_key_hash"],
                    "status": completion["status"],
                    "oracle_points": len(completion["oracle_points"]),
                    "confirmed_points": len(completion["confirmed_point_ids"]),
                    "confirmed_false_claims": len(completion["confirmed_false_claim_ids"]),
                    "synthetic": completion["synthetic"],
                },
                ensure_ascii=False,
            )
        )
        return 0

    if args.command == "history":
        import arena.benchmark.aggregation as _aggregation

        # R11 C3: oracle resolves from confirmed golden cases inside
        # aggregation unless the operator pins an explicit set — the same
        # default Web /history/metrics uses.
        oracle_points = (
            [point.strip() for point in args.oracle_points.split(",") if point.strip()]
            if args.oracle_points else None
        )
        evaluation = _aggregation.evaluate(Path(args.root), oracle_points=oracle_points, cohort=args.cohort)
        payload = json.dumps(evaluation, ensure_ascii=False, indent=2)
        if args.out:
            # R11: --out writes the de-identified report to a file (never ignored).
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(payload + "\n", encoding="utf-8", newline="\n")
            print(json.dumps({"cohort": args.cohort, "out": str(out_path), "tp": evaluation["tp"]}, ensure_ascii=False))
        else:
            print(payload)
        return 0

    if args.command == "compare":
        import arena.benchmark.comparison as _comparison

        # S18/S19: the real three-arm harness. Every arm runs in its own root;
        # arm B executes the frozen V1 CLI natively; the oracle scoring is
        # written back as mappings so `history` can recompute it.
        try:
            data = json.loads(Path(args.spec).read_text(encoding="utf-8"))
            if args.compare_command == "import":
                spec = _comparison.spec_from_dict(
                    data, base_dir=Path(args.spec).resolve().parent, allow_real=True,
                )
                arms = json.loads(Path(args.arms).read_text(encoding="utf-8"))
                if not isinstance(arms, dict):
                    raise _comparison.ComparisonError(
                        "the arms file must map arm name -> {run_dir, identity}"
                    )
                report = _comparison.import_comparison(
                    spec, base_root=Path(args.root), arms=arms,
                )
            else:
                spec = _comparison.spec_from_dict(
                    data, base_dir=Path(args.spec).resolve().parent,
                )
                report = _comparison.run_comparison(
                    spec,
                    base_root=Path(args.root),
                    v1_root=Path(args.v1_root) if args.v1_root else None,
                    v1_worktree=Path(args.v1_worktree) if args.v1_worktree else None,
                )
        except (_comparison.ComparisonError, OSError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(json.dumps({
                "comparison_id": report["comparison_id"],
                "artifact": report["artifact"],
                "summary": report["summary"],
                "arms": {
                    trial: {
                        "arm": record.get("arm"),
                        "kind": record.get("kind"),
                        "state": record.get("state"),
                        "frozen": record.get("frozen"),
                        "blocked": record.get("blocked", False),
                        "evaluation": record.get("evaluation"),
                    }
                    for trial, record in report["arms"].items()
                },
                "v1": {
                    "head": report["v1"].get("head"),
                    "ok": report["v1"].get("ok"),
                    "clean": report["v1"].get("clean"),
                },
                "limitations": report["limitations"],
                "recompute": report["recompute"],
            }, ensure_ascii=False))
        partial = report["summary"]["blocked"] or report["summary"]["failed"]
        return 0 if not partial else 3

    if args.command == "report":
        import arena.benchmark.backup as _backup

        # S17: the sanitized report is produced by backup.export_report, which
        # calls the SAME aggregation entry as history/Web — this command is the
        # real user path to it, not a library function only tests can reach.
        report = _backup.export_report(
            Path(args.root),
            cohort=args.cohort,
            out_dir=Path(args.out) if args.out else None,
        )
        metrics = report["metrics"]
        quality = metrics.get("quality") or {}
        print(json.dumps({
            "cohort": args.cohort,
            "metric_definition_version": report["metric_definition_version"],
            "tp": quality.get("tp"),
            "fp": quality.get("fp"),
            "fn": quality.get("fn"),
            "precision": quality.get("precision"),
            "recall": quality.get("recall"),
            "evaluable_samples": (metrics.get("counts") or {}).get("completed_evaluations"),
            "profiles": len(metrics.get("profiles") or []),
            "trends": len(metrics.get("trends") or []),
            "limitations": metrics.get("limitations") or [],
        }, ensure_ascii=False))
        return 0

    if args.command == "backup":
        import arena.benchmark.backup as _backup

        try:
            if args.restore:
                result = _backup.restore_backup(
                    Path(args.root), backup_dir=Path(args.backup_dir),
                )
                print(json.dumps(result, ensure_ascii=False))
                return 0
            manifest = _backup.backup_root(
                Path(args.root), backup_dir=Path(args.backup_dir),
            )
            print(json.dumps({
                "schema": manifest["schema"],
                "streams": len(manifest["streams"]),
                "files": len(manifest["files"]),
                "scope": manifest["scope"]["authority"],
            }, ensure_ascii=False))
            return 0
        except _backup.BackupError as exc:
            print(json.dumps({"error": "BACKUP_REFUSED", "detail": str(exc)}, ensure_ascii=False))
            return 2

    if args.command == "golden":
        import arena.benchmark.golden as _golden

        root = Path(args.root)
        try:
            if args.golden_command == "propose":
                provenance = {"source": args.provenance_source} if args.provenance_source else None
                record = _golden.propose(
                    root,
                    case_id=args.case_id, version=args.version, input_hash=args.input_hash,
                    oracle_version=args.oracle_version, split=args.split, claim=args.claim,
                    project_id=args.project_id, task_family=args.task_family,
                    near_duplicate_key=args.near_duplicate_key, provenance=provenance,
                )
                print(json.dumps({"case_id": record["case_id"], "version": record["version"], "status": "pending"}, ensure_ascii=False))
                return 0
            if args.golden_command == "approve":
                if not sys.stdin.isatty() or not sys.stdout.isatty():
                    print(json.dumps({"error": "GOLDEN_UNAUTHORIZED", "detail": "approval requires an interactive TTY (no piped/Skill approvals)"}, ensure_ascii=False))
                    return 2
                confirmed = _golden.confirm(
                    root,
                    case_id=args.case_id, version=args.version,
                    redaction_confirmed=args.redaction_confirmed,
                    authorization_ref=args.authorization_ref, reason=args.reason,
                    oracle_reviewed_hash=args.oracle_reviewed_hash,
                    channel="cli_tty", actor="human", human_reviewer="operator",
                )
                print(json.dumps({"case_id": confirmed["case_id"], "version": confirmed["version"], "status": "confirmed"}, ensure_ascii=False))
                return 0
            if args.golden_command == "show":
                record = _golden.show(root, case_id=args.case_id, version=args.version or None)
                print(json.dumps({"case_id": record["case_id"], "version": record["version"], "oracle_version": record["oracle_version"], "claim": record["claim"]}, ensure_ascii=False))
                return 0
            record = _golden.tombstone(
                root,
                case_id=args.case_id, version=args.version,
                authorization_ref=args.authorization_ref, reason=args.reason,
            )
            print(json.dumps(record, ensure_ascii=False))
            return 0
        except _golden.GoldenError as exc:
            code = "SPLIT_LEAK_RISK" if isinstance(exc, _golden.GoldenLeakRisk) else (
                "GOLDEN_PENDING" if isinstance(exc, _golden.GoldenPending) else "GOLDEN_ENTRY_REFUSED")
            print(json.dumps({"error": code, "detail": str(exc)}, ensure_ascii=False))
            return 2

    if args.command == "integrate":
        import arena.judge_packet as _judge_packet
        import arena.runner as _runner
        import arena.runtime.lifecycle as _lifecycle

        try:
            run = _runner.load_run(args.root, args.run_id)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        if run.manifest.get("strategy") != "team":
            print(json.dumps({"error": "integration decision applies to team runs only"}, ensure_ascii=False))
            return 2
        if run.manifest.get("team_integration_ok") is not None:
            print(json.dumps({"error": "integration already decided for this run"}, ensure_ascii=False))
            return 2
        if not run.manifest.get("awaiting_integration") and run.manifest.get("state") not in {"AWAITING_INTEGRATION", "VERIFYING"}:
            print(json.dumps({"error": "run is not awaiting integration"}, ensure_ascii=False))
            return 2
        accepted = args.decision == "accept"
        run.manifest["team_integration_ok"] = accepted
        run.manifest["awaiting_integration"] = False
        from arena.results import finalize_results

        quorum = finalize_results(run, args.root)
        _lifecycle.append_run_event(
            run,
            "TEAM_INTEGRATION_DECIDED",
            {"decision": args.decision, "reason": args.reason[:200]},
            key=f"team-integration-decided:{run.manifest['run_id']}:{args.decision}",
        )
        run.save_manifest()
        if accepted:
            _judge_packet.build_judge_packet(run, args.root)
            _runner.update_public_status(run, state="AWAITING_JUDGE")
        else:
            run.manifest["run_state"] = "INTEGRATION_REJECTED"
            _runner.update_public_status(run, state="INTEGRATION_REJECTED")
        print(json.dumps({"run_id": args.run_id, "integration": args.decision}, ensure_ascii=False))
        return 0

    if args.command == "decision":
        from arena.delivery.version import DecisionError, RunContext, create_decision

        try:
            run_dir = _run_dir(args)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        context = RunContext(run_dir)
        try:
            decision = create_decision(
                context,
                claim_id=args.claim,
                decision_type=args.decision_type,
                reason=args.reason,
                base_version=args.base_version,
                expected_snapshot_sha256=getattr(args, "snapshot_sha256", None),
            )
        except DecisionError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps({"decision_id": decision["decision_id"], "version": decision["version"]}, ensure_ascii=False))
        return 0
    if args.command == "apply":
        from arena.delivery.build_apply import (
            ApplyError,
            apply_plan,
            approve_apply,
            compute_plan_hash,
            plan_apply,
            verify_apply,
        )

        repo = Path(args.repo)
        try:
            run_dir = _run_dir(args)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        patches = {}
        for pair in args.patch:
            path, _, content = pair.partition("=")
            if not path:
                print(json.dumps({"error": f"invalid --patch pair: {pair!r}"}, ensure_ascii=False))
                return 2
            patches[path] = content
        plans_dir = run_dir / "apply"
        plans_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        plan_path = plans_dir / "plan.json"

        def _load_plan() -> dict:
            plan = _read_json_file(plan_path)
            if not isinstance(plan, dict):
                raise ApplyError("no persisted plan: run --mode plan first")
            if plan.get("plan_hash") != compute_plan_hash(plan):
                raise ApplyError("plan refused: persisted plan content does not match its plan hash")
            return plan

        try:
            if args.mode == "plan":
                if args.operator_plan:
                    if not args.files and not args.patch and not args.delete:
                        raise ApplyError(
                            "BLOCKED: empty operator plan — name real add/modify/delete operations"
                        )
                    result = plan_apply(
                        repo,
                        files=args.files,
                        patches=patches,
                        deletions=args.delete,
                        run_id=args.run_id,
                        source="operator",
                    )
                else:
                    frozen = _frozen_build_binding(run_dir, repo)
                    binding = frozen["binding"]
                    metadata = {
                        "binding_sha256": frozen["binding_sha256"],
                        "verdict_hash": frozen["verdict_hash"],
                        "winning_worker": frozen["winning_worker"],
                        "winning_slot": frozen["winning_slot"],
                    }
                    result = plan_apply(
                        repo,
                        files=list(binding.get("files") or []),
                        patches=dict(binding.get("patches") or {}),
                        deletions=list(binding.get("deletions") or []),
                        modes=dict(binding.get("modes") or {}),
                        expected_head=binding.get("base_head"),
                        run_id=args.run_id,
                        source="frozen_winner",
                        binding=metadata,
                        allow_empty=binding.get("no_changes") is True,
                    )
                    result["binding_base_head"] = binding.get("base_head")
                tmp_plan = plan_path.with_name(plan_path.name + f".{__import__('os').getpid()}.tmp")
                tmp_plan.write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
                tmp_plan.chmod(0o600)
                tmp_plan.replace(plan_path)
                _emit_apply_event(
                    run_dir,
                    "BUILD_APPLY_PLANNED",
                    {
                        "plan_hash": result["plan_hash"],
                        "result_hash": result.get("result_hash"),
                        "operations": len(result.get("operations") or []),
                        "source": result.get("source"),
                        "binding_sha256": (result.get("binding") or {}).get("binding_sha256"),
                    },
                    key=f"build-planned:{args.run_id}:{result['plan_hash']}",
                )
            elif args.mode == "preview":
                persisted = _load_plan() if plan_path.exists() else {}
                result = {
                    "mode": "preview",
                    "plan_hash": persisted.get("plan_hash"),
                    "operations": len(persisted.get("operations") or []),
                    "note": "preview records no writes",
                }
            elif args.mode == "approve":
                plan = _load_plan()
                result = approve_apply(
                    plan, reason=args.reason, approver="cli-operator", source="cli"
                )
                approvals_dir = plans_dir / "approvals"
                approvals_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
                approval_path = approvals_dir / f"{plan['plan_hash']}.json"
                tmp_approval = approval_path.with_name(
                    approval_path.name + f".{__import__('os').getpid()}.tmp"
                )
                tmp_approval.write_text(
                    json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
                )
                tmp_approval.chmod(0o600)
                tmp_approval.replace(approval_path)
                _emit_apply_event(
                    run_dir,
                    "BUILD_APPLY_APPROVED",
                    {
                        "plan_hash": plan["plan_hash"],
                        "result_hash": result.get("result_hash"),
                        "approver": result.get("approver"),
                        "source": result.get("source"),
                    },
                    key=f"build-approved:{args.run_id}:{plan['plan_hash']}",
                )
            elif args.mode == "apply":
                plan = _load_plan()
                approval_path = plans_dir / "approvals" / f"{plan['plan_hash']}.json"
                approval = _read_json_file(approval_path)
                if not isinstance(approval, dict):
                    raise ApplyError("unapproved: no persisted approval for this plan")
                result = apply_plan(
                    repo,
                    plan,
                    approval,
                    run_dir=run_dir,
                    acceptance_argv=_acceptance_argv(run_dir),
                )
            else:
                plan = _load_plan()
                result = verify_apply(
                    repo,
                    plan,
                    run_dir=run_dir,
                    acceptance_argv=_acceptance_argv(run_dir),
                )
                if result.get("acceptance") is None:
                    result["acceptance"] = {
                        "status": "NOT_CONFIGURED",
                        "passed": False,
                        "reason": "no acceptance command was frozen in the run config",
                    }
        except ApplyError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        except ValueError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        print(json.dumps(result, ensure_ascii=False))
        return 0
    if args.command == "freeze":
        from arena.judge_packet import freeze_verdict
        from arena.runner import load_run
        try:
            run = load_run(args.root, args.run_id)
        except RunRecoveryError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            return 2
        scorecard = json.loads(Path(args.scorecard).read_text(encoding="utf-8"))
        freeze_verdict(run, Path(args.verdict).read_text(encoding="utf-8"), scorecard)
        print(json.dumps({"run_id": args.run_id, "frozen": True}))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
