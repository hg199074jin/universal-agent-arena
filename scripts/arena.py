#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from arena.config import default_config, load_config
from arena.preflight import PreflightError, run_model_preflight
from arena.runner import cancel_run, run_existing, start_run, status_run, wait_run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="arena", description="Universal Agent Arena local runner")
    subparsers = parser.add_subparsers(dest="command", required=True)

    start = subparsers.add_parser("start", help="Create a run and start the local runner")
    start.add_argument("--task", required=True)
    start.add_argument("--input", required=True)
    start.add_argument("--config")
    start.add_argument("--workspace-type", choices=["Document", "Build"])
    start.add_argument("--review-depth", choices=["Standard", "Deep"])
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

    cancel = subparsers.add_parser("cancel", help="Cancel this run and its process tree")
    cancel.add_argument("run_id")
    cancel.add_argument("--root", default=".")

    reveal = subparsers.add_parser("reveal", help="Reveal identities after verdict freeze")
    reveal.add_argument("run_id")
    reveal.add_argument("--root", default=".")

    preflight = subparsers.add_parser("preflight", help="Verify and repair CLI default model settings")
    preflight.add_argument("--config")
    preflight.add_argument("--root", default=".")

    verify = subparsers.add_parser("verify", help="Re-check one finding by anonymous slot")
    verify.add_argument("run_id")
    verify.add_argument("--slot", required=True)
    verify.add_argument("--finding", required=True)
    verify.add_argument("--root", default=".")

    freeze = subparsers.add_parser("freeze", help="Freeze verdict and scorecard before reveal")
    freeze.add_argument("run_id")
    freeze.add_argument("--verdict", required=True)
    freeze.add_argument("--scorecard", required=True)
    freeze.add_argument("--root", default=".")

    cascade = subparsers.add_parser("cascade", help="Run Adaptive Model Cascade controller")
    cascade_sub = cascade.add_subparsers(dest="cascade_cmd", required=True)
    c_run = cascade_sub.add_parser("run", help="Execute or resume a cascade task spec")
    c_run.add_argument("--spec", required=True)
    c_run.add_argument("--resume", action="store_true")
    c_run.add_argument("--key-env", default="MAGPIE_CASCADE_KEY")
    c_run.add_argument("--config", help="Optional local cascade config override JSON")

    internal = subparsers.add_parser("_run", help=argparse.SUPPRESS)
    internal.add_argument("run_id")
    internal.add_argument("--root", default=".")
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "start":
        config = load_config(args.config) if args.config else default_config()
        preflight_report = None
        if config.model_expectations:
            try:
                preflight_report = run_model_preflight(config)
            except PreflightError as exc:
                print(json.dumps({"error": str(exc), "model_preflight": exc.report}, ensure_ascii=False))
                return 2
        run_id = start_run(
            args.root,
            args.task,
            args.input,
            config=config,
            workspace_type=args.workspace_type,
            review_depth=args.review_depth,
            quick=args.quick,
            rotation=args.rotation,
            allow_dirty=args.allow_dirty,
            preflight_report=preflight_report,
        )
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
        print(json.dumps(cancel_run(args.root, args.run_id), ensure_ascii=False))
        return 0
    if args.command == "_run":
        run_existing(args.root, args.run_id)
        return 0
    if args.command == "preflight":
        from arena.preflight import preflight_passed

        config = load_config(args.config) if args.config else default_config()
        try:
            report = run_model_preflight(config)
        except PreflightError as exc:
            print(json.dumps(exc.report, ensure_ascii=False, indent=2))
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if preflight_passed(report) else 2
    if args.command == "reveal":
        from arena.judge_packet import reveal
        print(json.dumps(reveal(args.root, args.run_id), ensure_ascii=False))
        return 0
    if args.command == "verify":
        from arena.judge_packet import verify_evidence
        print(json.dumps(verify_evidence(args.root, args.run_id, args.slot, args.finding), ensure_ascii=False))
        return 0
    if args.command == "freeze":
        from arena.judge_packet import freeze_verdict
        from arena.runner import load_run
        run = load_run(args.root, args.run_id)
        scorecard = json.loads(Path(args.scorecard).read_text())
        freeze_verdict(run, Path(args.verdict).read_text(), scorecard)
        print(json.dumps({"run_id": args.run_id, "frozen": True}))
        return 0
    if args.command == "cascade":
        if args.cascade_cmd == "run":
            from arena.cascade.cli import run_cascade_from_spec
            out = run_cascade_from_spec(
                Path(args.spec),
                resume=args.resume,
                gateway_key_env=args.key_env,
                config_path=args.config,
            )
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return 0 if out["status"] == "PASS" else 1
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
