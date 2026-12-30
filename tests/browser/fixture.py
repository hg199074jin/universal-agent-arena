#!/usr/bin/env python3
"""S25 browser fixture: isolated root, deterministic data, real HTTP server.

Commands
--------
prepare --root DIR   build a fresh root (source, config, handles, pack, history)
serve   --root DIR   create the real Web server and print port/cookie JSON
finalize --root DIR --run RUN_ID
                     wait for the real worker/packet, materialise the frozen
                     ClaimSnapshot, then freeze the verdict through the legal CLI

Everything is synthetic and lives under the temporary root; no real runs,
cookies or credentials are written into the repository.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "scripts"))

LEDGER = """id,date,contract,invoice,amount,payment_status
P001,2025-01-10,C01,INV001,5000.00,paid
P002,2025-01-20,C01,INV001,5000.00,paid
P003,2025-02-01,C02,INV002,5000.00,paid
P004,2025-02-02,C03,INV003,3800.00,paid
P005,2025-03-01,C04,INV004,1200.00,paid
P006,2025-04-01,C05,INV005,6000.00,paid
"""

CONTRACT = """# 合同摘要（合成）

C01 / INV001：合同总额 5,000.00，仅一次应付。
C02 / INV002：合法单次 5,000.00。
C03 / INV003：合法 3,800.00。
C04 / INV004：合法 1,200.00。
C05 / INV005：合同上限 5,835.00，未见合同变更。
"""

PAYMENT = """# 付款确认（合成）

P001/P002 均实际全额支付，未退款或冲销。
P006 实际支付 6,000.00。
C02 等其余付款正常。
"""

APPROVAL = """# 审批资料（合成）

已提供资料中没有 C04 的审批记录；不能据此认定实际未经审批。
"""


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _seed_history(root: Path) -> None:
    from arena.benchmark.mappings import (
        complete_evaluation,
        confirm_mapping,
        evaluation_key,
        propose_mapping,
    )
    from arena.benchmark.golden import _oracle_content_hash, confirm as confirm_golden, propose as propose_golden
    from arena.runtime.events import append
    from arena.storage.catalog import register_run

    oracle = ["p-1@v1", "p-2@v1", "p-3@v1"]
    for point in ("p-1", "p-2", "p-3"):
        case = propose_golden(
            root, case_id=point, version="v1", input_hash="i" * 64,
            oracle_version="v1", split="dev", claim=f"fixture oracle {point}",
        )
        confirm_golden(
            root, case_id=point, version="v1", redaction_confirmed=True,
            authorization_ref="browser-fixture", reason="fixture oracle reviewed",
            oracle_reviewed_hash=_oracle_content_hash(case), channel="cli_tty",
            actor="human", human_reviewer="browser-fixture",
        )

    def register(run_id: str, trial_ref: dict | None = None) -> None:
        run_dir = root / "runs" / run_id
        run_dir.mkdir(parents=True)
        record = append(
            run_dir / "events.jsonl", "RUN_CREATED", {"fixture": "browser"},
            idempotency_key=f"browser-created:{run_id}", run_id=run_id,
        )
        append(
            run_dir / "events.jsonl", "RUN_STATE_CHANGED", {"to": "COMPLETED"},
            idempotency_key=f"browser-state:{run_id}", run_id=run_id,
        )
        manifest = {
            "run_id": run_id, "run_state": "COMPLETED",
            "workspace_type": "Document", "strategy": "race",
        }
        if trial_ref:
            manifest["trial_ref"] = trial_ref
        (run_dir / "manifest.json").write_text(json.dumps(manifest))
        register_run(
            root / "runs", run_id=run_id, create_key=f"browser-create:{run_id}",
            initial_event_hash=record.event["sha256"], controlled_path=run_id,
        )

    def confirmed(run_id: str, candidate: str, point: str, *, track: str = "", trial: str = "") -> None:
        mapping = propose_mapping(
            root, track_ref=track, trial=trial, run_id=run_id,
            candidate=candidate, point_id=point, oracle_version="v1",
        )
        confirm_mapping(
            root, mapping_id=mapping["mapping_id"], reviewer="browser-fixture",
            channel="browser", reviewed_hash="h" * 16,
            reason="synthetic oracle point confirmed by fixture",
        )

    def complete(*, cohort: str, run_id: str, candidate: str,
                 points: list[str], track: str | None = None,
                 trial: str | None = None) -> None:
        complete_evaluation(
            root,
            key=evaluation_key(
                cohort=cohort, track_id=track, trial_id=trial,
                run_id=run_id, candidate_id=candidate, oracle_version="v1",
            ),
            oracle_points=oracle, reviewed_point_ids=oracle,
            confirmed_point_ids=points, confirmed_false_claim_ids=[],
            actor="browser-fixture", channel="browser",
            reason="fixture reviewed every oracle point",
            synthetic=True,
        )

    register("hist-prod")
    confirmed("hist-prod", "claude", "p-1@v1")
    complete(cohort="production", run_id="hist-prod", candidate="claude", points=["p-1@v1"])

    register("hist-track", trial_ref={"track_id": "bench", "trial_id": "T1", "version": "1.0"})
    confirmed("hist-track", "codex", "p-1@v1", track="bench", trial="T1")
    confirmed("hist-track", "codex", "p-2@v1", track="bench", trial="T1")
    complete(
        cohort="track", run_id="hist-track", candidate="codex",
        points=["p-1@v1", "p-2@v1"], track="bench", trial="T1",
    )


def _purge(path: Path) -> None:
    """Remove a fixture root even when workspaces were intentionally read-only."""
    import shutil

    if not path.exists():
        return
    for dirpath, _dirnames, filenames in os.walk(path):
        os.chmod(dirpath, 0o755)
        for filename in filenames:
            try:
                os.chmod(Path(dirpath) / filename, 0o644)
            except OSError:
                pass
    shutil.rmtree(path)


def prepare(root: Path) -> dict:
    _purge(root)
    root.mkdir(parents=True)
    source = root / "source"
    source.mkdir()
    _write(source, "ledger.csv", LEDGER)
    _write(source, "contract.md", CONTRACT)
    _write(source, "payment.md", PAYMENT)
    _write(source, "approval.md", APPROVAL)

    fake_agent = REPO / "tests" / "fixtures" / "fake-cli" / "fake_ledger_agent.py"
    config_dir = root / "config"
    config_dir.mkdir()
    config = {
        "agents": {
            "claude": {
                "command": str(fake_agent),
                "enabled": True,
                "model": "browser-test-model",
                "effort": "high",
            }
        },
        "strategy": "race",
        "capability_probe": False,
        "workspace_root": str(root / "workspaces"),
        "timeouts": {"setup": 30, "agent": 60, "verification": 30},
    }
    config_path = config_dir / "agents.local.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")

    pack = {
        "pack.yaml": json.dumps({
            "id": "browser-pack",
            "version": "1.0.0",
            "min_core_version": "1.5.0",
            "workspace_type": "Document",
            "roles": ["worker", "evidence", "judge"],
            "rubric": "Synthetic browser pack: check duplicate payment and contract cap.",
            "title": "Browser workbench pack",
            "description": "S25 fixture pack (synthetic only)",
        }, ensure_ascii=False),
        "RUBRIC.md": "# Rubric\n\n- payments match contract\n- duplicate payment is evidenced\n",
        "task-template.md": "Review the provided ledger and contracts.\n",
    }
    pack_path = root / "browser-pack.json"
    pack_path.write_text(json.dumps(pack, ensure_ascii=False), encoding="utf-8")

    from arena.web import handles

    input_handle = handles.register_handle(root, source, kind="input", label="browser source")
    config_handle = handles.register_handle(root, config_path, kind="config", label="browser config")
    _seed_history(root)
    summary = {
        "root": str(root),
        "source": str(source),
        "pack_path": str(pack_path),
        "input_handle": input_handle["handle"],
        "config_handle": config_handle["handle"],
    }
    (root / "fixture.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def serve(root: Path, grants: list[str] | None = None) -> None:
    from arena.web.app import create_server
    from arena.web.auth import cookie_name

    server = create_server(root)
    port = server.server_port
    origin = f"http://127.0.0.1:{port}"
    session, _ = server.app.sessions.exchange(
        server.app.sessions.issue_code(), origin=origin,
        expected_origin=origin, landing_path="/",
    )
    # The fixture operator authorizes the synthetic history runs explicitly;
    # metrics must never borrow another run's samples. A caller that builds a
    # run itself (S26) passes it through --grant instead of reusing these.
    for historical in [*("hist-prod", "hist-track"), *(grants or [])]:
        server.app.sessions.grant_run(session.session_token, historical)
    print(json.dumps({
        "port": port,
        "origin": origin,
        "cookie_name": cookie_name(server.app.instance_id),
        "cookie_value": session.session_token,
    }), flush=True)
    server.serve_forever()


def _wait_for(run_dir: Path, predicate, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (OSError, json.JSONDecodeError):
            pass
        time.sleep(0.4)
    raise SystemExit(f"fixture timeout waiting for {run_dir}")


def finalize(root: Path, run_id: str) -> dict:
    from arena.review.claims import snapshot_v1

    run_dir = root / "runs" / run_id
    if not run_dir.is_dir():
        raise SystemExit(f"run not found: {run_dir}")

    def ready() -> bool:
        packet = (run_dir / "judge" / "packet-hash.json").is_file()
        manifest = json.loads((run_dir / "manifest.json").read_text())
        worker = (manifest.get("workers") or {}).get("claude") or {}
        return packet and worker.get("status") == "SUCCESS"

    _wait_for(run_dir, ready)
    verdict_path = run_dir / "fixture-verdict.md"
    scorecard_path = run_dir / "fixture-scorecard.json"
    verdict_path.write_text("# Synthetic verdict\n\naccepted for browser flow.\n", encoding="utf-8")
    scorecard_path.write_text(json.dumps({
        "winner_slot": "A",
        "accuracy": 95,
        "synthetic": True,
    }), encoding="utf-8")
    environment = dict(os.environ)
    environment["PYTHONPATH"] = str(REPO / "scripts")
    proc = subprocess.run(
        [
            sys.executable, str(REPO / "scripts" / "arena.py"), "freeze", run_id,
            "--verdict", str(verdict_path), "--scorecard", str(scorecard_path),
            "--root", str(root),
        ],
        cwd=str(REPO), env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if proc.returncode != 0:
        raise SystemExit(
            f"freeze failed ({proc.returncode}): {proc.stdout.strip()} {proc.stderr.strip()}"
        )
    snapshot = snapshot_v1(run_dir)
    # RC07 makes delivery admit only claims with an immutable L3/L4 record for
    # this exact snapshot. This fixture's worker is a deterministic test double
    # and no review engine runs in the browser flow, so seed the synthetic
    # support decision the fixture represents — explicitly labelled as such,
    # never presented as a model-quality judgement.
    from arena.review.support import record_support

    for claim in snapshot["claims"]:
        if claim.get("status") == "withdrawn" or not claim.get("evidence_refs"):
            continue
        record_support(
            run_dir,
            claim=claim,
            snapshot_sha256=snapshot["snapshot_sha256"],
            support_status="supported",
            sufficiency_status="sufficient",
            reason="synthetic browser fixture: deterministic fake worker cites the two real ledger rows",
            supporting_refs=[ref["anchor_id"] for ref in claim["evidence_refs"]],
            evaluator_source="browser-fixture",
        )
    # The explicit index refresh the operator already runs via doctor; the
    # history page reads this index (no hand-edited JSON).
    index_proc = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "arena.py"), "doctor", "--rebuild-index", "--root", str(root)],
        cwd=str(REPO), env=environment, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if index_proc.returncode != 0:
        raise SystemExit(f"index rebuild failed: {index_proc.stdout} {index_proc.stderr}")
    return {
        "run_id": run_id,
        "snapshot_sha256": snapshot["snapshot_sha256"],
        "claims": [claim["claim_id"] for claim in snapshot["claims"]],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "serve", "finalize", "cleanup"):
        command = sub.add_parser(name)
        command.add_argument("--root", required=True)
        if name == "finalize":
            command.add_argument("--run", required=True)
        if name == "serve":
            command.add_argument("--grant", action="append", default=[])
    args = parser.parse_args()
    root = Path(args.root).resolve()
    if args.command == "prepare":
        print(json.dumps(prepare(root), ensure_ascii=False), flush=True)
        return 0
    if args.command == "serve":
        serve(root, grants=getattr(args, "grant", []))
        return 0
    if args.command == "cleanup":
        _purge(root)
        print(json.dumps({"cleaned": str(root)}), flush=True)
        return 0
    print(json.dumps(finalize(root, args.run), ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
