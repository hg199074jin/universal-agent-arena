"""Gate A remediation negative tests (GA-003, GA-005, GA-006, GA-007, GA-008).

Each test maps to a reviewer finding with the frozen rule it enforces.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.manifest import create_run
from arena.runtime import lease as lease_module
from arena.runtime import state as state_machine
from arena.runtime.events import append, replay
from arena.runtime.recovery import scan_leftovers
from arena.storage.catalog import catalog_path, register_run, tombstone_run
from arena.workspaces import document_manifest


ROOT = Path(__file__).resolve().parents[2]
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
TOGGLE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent_toggle.py"


class StateGuardTests(unittest.TestCase):
    """GA-003: terminal Run states reject ALL outgoing transitions (R17)."""

    def test_every_terminal_run_state_rejects_every_target(self):
        for terminal in state_machine.RUN_TERMINAL:
            for target in state_machine.RUN_STATES:
                with self.assertRaises(state_machine.StateError):
                    state_machine.validate_run_transition(terminal, target)

    def test_blocked_to_interrupted_probe_now_raises(self):
        with self.assertRaises(state_machine.StateError):
            state_machine.validate_run_transition("BLOCKED", "INTERRUPTED")

    def test_blind_state_is_irreversible(self):
        state_machine.validate_blind_transition("SEALED", "REVEALED")
        for source in ("REVEALED", "COMPROMISED"):
            for target in ("SEALED", "REVEALED", "COMPROMISED"):
                with self.assertRaises(state_machine.StateError):
                    state_machine.validate_blind_transition(source, target)


class CatalogIdempotencyTests(unittest.TestCase):
    """GA-008: idempotency compares the COMPLETE registration payload."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        runs = self.root / "runs"
        for rel in ("runs/run-1", "runs/other"):
            stream = self.root / rel / "events.jsonl"
            stream.parent.mkdir(parents=True)
            append(
                stream,
                "RUN_CREATED",
                {"task_hash": "a" * 64},
                idempotency_key="create-run-1",
                stream_id="run-1",
                run_id="run-1",
            )
        # Make both streams byte-identical so initial hashes match.
        (self.root / "runs/other/events.jsonl").write_bytes(
            (self.root / "runs/run-1/events.jsonl").read_bytes()
        )
        self.hash = replay(self.root / "runs/run-1/events.jsonl")[0].event["sha256"]
        self.runs = runs

    def tearDown(self):
        self.tmp.cleanup()

    def catalog_records(self):
        catalog = catalog_path(self.runs)
        return replay(catalog) if catalog.exists() else []

    def test_same_key_same_payload_returns_original(self):
        first = register_run(
            self.runs, "run-1", create_key="same-key",
            initial_event_hash=self.hash, controlled_path="run-1",
        )
        second = register_run(
            self.runs, "run-1", create_key="same-key",
            initial_event_hash=self.hash, controlled_path="run-1",
        )
        self.assertEqual(first.seq, second.seq)
        self.assertEqual(len(self.catalog_records()), 1)

    def test_same_key_different_controlled_path_conflicts_without_append(self):
        register_run(
            self.runs, "run-1", create_key="same-key",
            initial_event_hash=self.hash, controlled_path="run-1",
        )
        before = len(self.catalog_records())
        with self.assertRaises(Exception) as ctx:
            register_run(
                self.runs, "run-1", create_key="same-key",
                initial_event_hash=self.hash, controlled_path="other",
            )
        self.assertIn("different payload", str(ctx.exception))
        self.assertEqual(len(self.catalog_records()), before)

    def test_same_key_different_hash_conflicts_without_append(self):
        register_run(
            self.runs, "run-1", create_key="same-key",
            initial_event_hash=self.hash, controlled_path="run-1",
        )
        before = len(self.catalog_records())
        with self.assertRaises(Exception):
            register_run(
                self.runs, "run-1", create_key="same-key",
                initial_event_hash="0" * 64, controlled_path="run-1",
            )
        self.assertEqual(len(self.catalog_records()), before)

    def test_different_key_conflicts(self):
        register_run(
            self.runs, "run-1", create_key="key-a",
            initial_event_hash=self.hash, controlled_path="run-1",
        )
        with self.assertRaises(Exception) as ctx:
            register_run(
                self.runs, "run-1", create_key="key-b",
                initial_event_hash=self.hash, controlled_path="run-1",
            )
        self.assertIn("another create_key", str(ctx.exception))

    def test_tombstoned_reregistration_refused(self):
        register_run(
            self.runs, "run-1", create_key="key-a",
            initial_event_hash=self.hash, controlled_path="run-1",
        )
        tombstone_run(self.runs, "run-1", reason="test")
        with self.assertRaises(Exception):
            register_run(
                self.runs, "run-1", create_key="key-a",
                initial_event_hash=self.hash, controlled_path="run-1",
            )


def result_with_identity():
    return {
        "schema_version": "1.0",
        "summary": "Neutral worker output.",
        "findings": [
            {
                "finding_id": "F-1",
                "statement": "Payment milestone missing.",
                "kind": "risk",
                "evidence_refs": [
                    {
                        "relative_path": "input/contract.md",
                        "locator": "line 2",
                        "excerpt_or_value": "No payment milestone is stated.",
                    }
                ],
                "reasoning": "Delivery is defined without payment timing.",
                "counter_evidence": [],
                "limitations": [],
                "severity": "important",
                "confidence": 0.8,
                "follow_up": "Request the payment schedule.",
            }
        ],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }


class FreezeRevealGuardTests(unittest.TestCase):
    """GA-003: freeze requires JUDGING + artifacts; reveal requires VERDICT_FROZEN + SEALED."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "contract.md").write_text("Section 3\nNo payment milestone is stated.\n")
        from arena.judge_packet import build_judge_packet

        self.build_judge_packet = build_judge_packet

    def tearDown(self):
        self.tmp.cleanup()

    def make_run(self, target: str = "JUDGING"):
        run = create_run(self.root, task_sha256="b" * 64, workspace_type="Document")
        (run.run_dir / "task.md").write_text("# Task\nReview the contract.\n")
        run.manifest["source_root"] = str(self.source)
        run.manifest["input_manifest"] = document_manifest(self.source)
        from arena.runtime.lifecycle import transition_run

        chain = ["PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
                 "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"]
        for state in chain[: chain.index(target) + 1]:
            transition_run(run, state)
        for worker_id in ["claude", "codex"]:
            snapshot = run.run_dir / "workers" / worker_id / "snapshot"
            snapshot.mkdir(parents=True)
            (snapshot / "result.json").write_text(json.dumps(result_with_identity()))
            (snapshot / "report.md").write_text("Neutral report.\n")
            run.manifest["workers"][worker_id]["status"] = "SUCCESS"
            run.manifest["workers"][worker_id]["eligible"] = True
        run.save_manifest()
        self.build_judge_packet(run, self.root)
        return run

    def test_freeze_outside_judging_is_refused_without_artifacts(self):
        from arena.judge_packet import JudgePacketError, freeze_verdict

        run = self.make_run(target="RUNNING")
        with self.assertRaises(JudgePacketError):
            freeze_verdict(run, "# Verdict\n", {"verdict": "PASS"})
        self.assertFalse((run.run_dir / "judge" / "freeze.json").exists())

    def test_freeze_requires_complete_packet_artifacts(self):
        from arena.judge_packet import JudgePacketError, freeze_verdict

        run = self.make_run()
        (run.run_dir / "judge" / "packet-hash.json").unlink()
        with self.assertRaises(JudgePacketError):
            freeze_verdict(run, "# Verdict\n", {"verdict": "PASS"})

    def test_reveal_before_freeze_repeated_reveal_and_compromised(self):
        from arena.judge_packet import JudgePacketError, freeze_verdict, reveal

        run = self.make_run()
        run_id = run.manifest["run_id"]
        with self.assertRaises(JudgePacketError):
            reveal(self.root, run_id)

        freeze_verdict(run, "# Verdict\nSupported.\n", {"verdict": "PASS"})
        reveal(self.root, run_id)
        first = replay(run.run_dir / "events.jsonl")
        self.assertEqual([r.event["kind"] for r in first].count("REVEALED"), 1)
        with self.assertRaises(JudgePacketError):
            reveal(self.root, run_id)
        second = replay(run.run_dir / "events.jsonl")
        self.assertEqual(len(first), len(second))  # refusal mutates nothing

        other = self.make_run()
        freeze_verdict(other, "# Verdict\nSupported.\n", {"verdict": "PASS"})
        other.manifest["blind_state"] = "COMPROMISED"
        other.save_manifest()
        with self.assertRaises(JudgePacketError):
            reveal(self.root, other.manifest["run_id"])


class LeaseTests(unittest.TestCase):
    """GA-007: heartbeat lease classification and doctor scan (read-only)."""

    def test_classify_with_fake_clock(self):
        record = {"heartbeat_at": 1000, "pid": 1, "start_token": "t"}
        fresh = lease_module.classify_lease(
            record, now=1010, stale_after=15, process_alive=True, identity_matches=True
        )
        self.assertEqual(fresh, "fresh")
        stale_live = lease_module.classify_lease(
            record, now=1030, stale_after=15, process_alive=True, identity_matches=True
        )
        self.assertEqual(stale_live, "stale_live_pid")
        stale_dead = lease_module.classify_lease(
            record, now=1030, stale_after=15, process_alive=False, identity_matches=False
        )
        self.assertEqual(stale_dead, "identity_mismatch")
        stale_dead = lease_module.classify_lease(
            {"heartbeat_at": 1000, "start_token": ""}, now=1030, stale_after=15,
            process_alive=False, identity_matches=False,
        )
        self.assertEqual(stale_dead, "identity_mismatch")
        dead = lease_module.classify_lease(
            {"heartbeat_at": 1000, "start_token": "t"}, now=1030, stale_after=15,
            process_alive=False, identity_matches=True,
        )
        self.assertEqual(dead, "stale_dead_pid")

    def test_scan_leftovers_reports_and_does_not_mutate(self):
        from arena.process import pid_start_token

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            root = Path(d)
            runs = root / "runs"
            run_id = "run-scan"
            stream = runs / run_id / "events.jsonl"
            stream.parent.mkdir(parents=True)
            append(stream, "RUN_CREATED", {"task_hash": "a" * 64},
                   idempotency_key="create-run-scan", stream_id=run_id, run_id=run_id)
            append(stream, "EXTERNAL_INTENT",
                   {"operation_id": "spawn:run-scan-claude-1", "kind": "cli_spawn",
                    "target": "claude", "attempt": "run-scan-claude-1", "request_hash": "x"},
                   idempotency_key="spawn-intent:run-scan-claude-1",
                   stream_id=run_id, run_id=run_id)
            first_hash = replay(stream)[0].event["sha256"]
            register_run(runs, run_id, create_key="k", initial_event_hash=first_hash,
                         controlled_path=run_id)
            attempt = runs / run_id / "attempts" / "run-scan-claude-1"
            lease_module.write_lease(
                attempt, run_id=run_id, worker_id="claude",
                attempt_id="run-scan-claude-1", pid=os.getpid(),
                start_token=pid_start_token(os.getpid()), now=0,
            )
            orphan = runs / "orphan-run"
            orphan.mkdir()
            (orphan / "events.jsonl").write_text("")
            before = {
                path: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (stream, catalog_path(runs), attempt / "lease.json")
            }
            scan = scan_leftovers(runs)
            after = {
                path: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (stream, catalog_path(runs), attempt / "lease.json")
            }
            self.assertEqual(before, after)
            self.assertIn("orphan-run", scan["unregistered_leftovers"])
            self.assertTrue(scan["attempts"])
            self.assertEqual(scan["attempts"][0]["class"], "stale_live_pid")
            self.assertEqual(scan["attempts"][0]["recommended_state"], "INTERRUPTED")
            ops = {item["operation_id"] for item in scan["unknown_intents"]}
            self.assertIn("spawn:run-scan-claude-1", ops)
            self.assertTrue(all(item["action"] == "no_auto_resend" for item in scan["unknown_intents"]))

    def test_doctor_scan_leftovers_cli(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
            root = Path(d)
            (root / "runs").mkdir()
            env = dict(os.environ, PYTHONPATH=str(ROOT / "scripts"))
            result = subprocess.run(
                [sys.executable, str(ROOT / "scripts" / "arena.py"),
                 "doctor", "--scan-leftovers", "--root", str(root)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertIn("attempts", payload)
            self.assertIn("unknown_intents", payload)


class CancelIntentTests(unittest.TestCase):
    """GA-006: intent is durable before any signal; uncertain cleanup is INTERRUPTED."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = default_config()
        self.config.agents = {
            "claude": AgentConfig(command=str(FAKE_AGENT), enabled=True),
            "codex": AgentConfig(command=str(TOGGLE_AGENT), enabled=True),
        }
        self.config.max_concurrency = 2
        os.environ["FAKE_SLEEP_SECONDS"] = "8"

    def tearDown(self):
        os.environ.pop("FAKE_SLEEP_SECONDS", None)
        os.environ.pop("FAKE_MODE", None)
        self.tmp.cleanup()

    def test_intent_precedes_kill_and_crash_is_interrupted(self):
        from arena import runner as runner_module

        run_id = runner_module.start_run(
            self.root, self.task, self.source, config=self.config, workspace_type="Document"
        )
        deadline = time.time() + 15
        pids_path = self.root / "runs" / run_id / "worker-pids.json"
        while time.time() < deadline:
            try:
                if len(json.loads(pids_path.read_text())) >= 2:
                    break
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(0.05)

        calls = {"killed": 0}

        def boom(*args, **kwargs):
            calls["killed"] += 1
            raise RuntimeError("injected cleanup failure")

        original = runner_module.cancel_process
        runner_module.cancel_process = boom
        try:
            result = runner_module.cancel_run(self.root, run_id)
        finally:
            runner_module.cancel_process = original
        self.assertGreaterEqual(calls["killed"], 1)
        self.assertEqual(result["state"], "INTERRUPTED")
        events = replay(self.root / "runs" / run_id / "events.jsonl")
        kinds = [record.event["kind"] for record in events]
        intent_index = kinds.index("CANCEL_REQUESTED")
        completed_index = kinds.index("CANCEL_COMPLETED")
        self.assertLess(intent_index, completed_index)
        changed = [record for record in events if record.event["kind"] == "RUN_STATE_CHANGED"
                   and record.payload.get("to") == "INTERRUPTED"]
        self.assertTrue(changed)
        changed_index = kinds.index("RUN_STATE_CHANGED", completed_index + 1)
        self.assertLess(completed_index, changed_index)
        completed = events[completed_index]
        self.assertFalse(completed.payload["cleanup_verified"])
        # Repeat cancel is idempotent: no new events, terminal state unchanged.
        count = len(events)
        again = runner_module.cancel_run(self.root, run_id)
        self.assertEqual(again["state"], "INTERRUPTED")
        self.assertEqual(len(replay(self.root / "runs" / run_id / "events.jsonl")), count)
        # Cleanup real processes that the injected failure left alive.
        try:
            entries = json.loads(pids_path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            entries = {}
        for entry in entries.values():
            original(int(entry.get("pid", 0)), str(entry.get("start_token", "")))
        time.sleep(1.0)


class ReplayModelEvidenceTests(unittest.TestCase):
    """GA-005: replay attempt evidence is fresh; old attempt evidence is preserved."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = default_config()
        self.config.agents = {
            "claude": AgentConfig(command=str(FAKE_AGENT), enabled=True),
            "codex": AgentConfig(command=str(TOGGLE_AGENT), enabled=True),
        }
        self.config.max_concurrency = 2
        os.environ["FAKE_MODEL"] = "model-a"
        os.environ["FAKE_TOGGLE_SLEEP_SECONDS"] = "6"

    def tearDown(self):
        for key in ("FAKE_MODEL", "FAKE_SLEEP_SECONDS", "FAKE_TOGGLE_SLEEP_SECONDS", "FAKE_MODE"):
            os.environ.pop(key, None)
        self.tmp.cleanup()

    def test_replay_observed_evidence_is_attempt_scoped(self):
        from arena import runner as runner_module

        run_id = runner_module.start_run(
            self.root, self.task, self.source, config=self.config, workspace_type="Document"
        )
        deadline = time.time() + 15
        run = runner_module.load_run(self.root, run_id)
        while time.time() < deadline:
            run = runner_module.load_run(self.root, run_id)
            if run.manifest["workers"]["claude"]["status"] == "SUCCESS":
                break
            time.sleep(0.05)
        self.assertEqual(run.manifest["workers"]["claude"]["status"], "SUCCESS")
        old_attempt = run.manifest["workers"]["claude"]["current_attempt_id"]
        old_evidence = json.loads(
            (run.run_dir / "attempts" / old_attempt / "model-evidence.json").read_text()
        )
        self.assertEqual(old_evidence["observed"]["model"], "model-a")

        os.environ.pop("FAKE_MODEL", None)
        slot = next(s for s, w in run.slot_to_worker.items() if w == "claude")
        result = runner_module.replay_slot(self.root, run_id, slot)
        run = runner_module.load_run(self.root, run_id)
        current = run.manifest["workers"]["claude"]
        self.assertEqual(current["current_attempt_id"], result["attempt_id"])
        self.assertIsNone(current.get("model"))
        self.assertIsNone(current.get("provider"))
        observed = current["model_evidence"]["observed"]
        self.assertIsNone(observed["model"])
        self.assertEqual(observed["reason"], "cli_envelope_not_exposed")
        new_evidence = json.loads(
            (run.run_dir / "attempts" / result["attempt_id"] / "model-evidence.json").read_text()
        )
        self.assertIsNone(new_evidence["observed"]["model"])
        self.assertEqual(new_evidence["observed"]["reason"], "cli_envelope_not_exposed")
        # Previous attempt keeps its own evidence.
        kept = json.loads((run.run_dir / "attempts" / old_attempt / "model-evidence.json").read_text())
        self.assertEqual(kept["observed"]["model"], "model-a")
        runner_module.cancel_run(self.root, run_id)


class AttemptImmutabilityTests(unittest.TestCase):
    """GA-003 residual: terminal attempts are immutable and _run refuses re-entry."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = default_config()
        self.config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        self.config.max_concurrency = 1

    def tearDown(self):
        self.tmp.cleanup()

    def test_terminal_attempt_outcome_raises(self):
        from arena.runner import _validate_attempt_outcome

        with self.assertRaises(state_machine.StateError):
            _validate_attempt_outcome("SUCCEEDED", "FAILED")
        with self.assertRaises(state_machine.StateError):
            _validate_attempt_outcome("FAILED", "SUCCEEDED")
        with self.assertRaises(state_machine.StateError):
            _validate_attempt_outcome("CANCELLED", "INTERRUPTED")

    def test_run_existing_refuses_terminal_run_without_mutation(self):
        from arena import runner as runner_module

        run_id = runner_module.start_run(
            self.root, self.task, self.source, config=self.config, workspace_type="Document"
        )
        final = runner_module.wait_run(self.root, run_id, timeout=30)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        events_path = self.root / "runs" / run_id / "events.jsonl"
        before = events_path.read_bytes()
        run = runner_module.load_run(self.root, run_id)
        status_before = run.manifest["workers"]["claude"]["status"]
        with self.assertRaises(runner_module.RunRecoveryError):
            runner_module.run_existing(self.root, run_id)
        self.assertEqual(events_path.read_bytes(), before)
        run = runner_module.load_run(self.root, run_id)
        self.assertEqual(run.manifest["workers"]["claude"]["status"], status_before)

    def test_success_worker_stale_lease_does_not_interrupt_running_run(self):
        import os
        import time

        from arena.manifest import create_run
        from arena.process import pid_start_token
        from arena.runner import status_run
        from arena.runtime.lease import write_lease

        run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        run.manifest["state"] = "RUNNING"
        run.manifest["run_state"] = "RUNNING"
        run.manifest["runner"] = {"pid": os.getpid(), "start_token": pid_start_token(os.getpid())}
        run.manifest["workers"]["claude"].update(
            {"status": "SUCCESS", "current_attempt_id": run.manifest["run_id"] + "-claude-1"}
        )
        run.manifest["workers"]["codex"].update(
            {"status": "RUNNING", "current_attempt_id": run.manifest["run_id"] + "-codex-1"}
        )
        run.save_manifest()
        token = pid_start_token(os.getpid())
        # Completed worker: its heartbeat stopped long ago; must be ignored.
        write_lease(
            run.run_dir / "attempts" / (run.manifest["run_id"] + "-claude-1"),
            run_id=run.manifest["run_id"], worker_id="claude",
            attempt_id=run.manifest["run_id"] + "-claude-1",
            pid=os.getpid(), start_token=token, now=time.time() - 100,
        )
        # Active worker: fresh lease.
        write_lease(
            run.run_dir / "attempts" / (run.manifest["run_id"] + "-codex-1"),
            run_id=run.manifest["run_id"], worker_id="codex",
            attempt_id=run.manifest["run_id"] + "-codex-1",
            pid=os.getpid(), start_token=token, now=time.time(),
        )
        status = status_run(self.root, run.manifest["run_id"])
        self.assertEqual(status["state"], "RUNNING")
        self.assertEqual(run.manifest["workers"]["claude"]["status"], "SUCCESS")

    def test_unknown_intent_refuses_recovery_without_respawn(self):
        import os
        import time

        from arena import runner as runner_module

        os.environ["FAKE_SLEEP_SECONDS"] = "30"
        try:
            run_id = runner_module.start_run(
                self.root, self.task, self.source, config=self.config, workspace_type="Document"
            )
            deadline = time.time() + 20
            pids_path = self.root / "runs" / run_id / "worker-pids.json"
            while time.time() < deadline:
                try:
                    if json.loads(pids_path.read_text()):
                        break
                except (FileNotFoundError, json.JSONDecodeError):
                    pass
                time.sleep(0.1)
            run = runner_module.load_run(self.root, run_id)
            self.assertIn(
                run.manifest["workers"]["claude"]["status"], {"PENDING", "STARTING", "RUNNING"}
            )
            original_runner_pid = run.manifest["runner"]["pid"]
            with self.assertRaises(runner_module.RunRecoveryError) as ctx:
                runner_module.run_existing(self.root, run_id)
            self.assertIn("no auto-resend", str(ctx.exception))
            # A declined recovery must not claim the run: the manifest still
            # points at the real (dead) runner, and no SIGTERM handler was
            # installed in this caller. This is what makes the subsequent
            # cancel target the runner instead of the caller's process group.
            self.assertEqual(
                runner_module.load_run(self.root, run_id).manifest["runner"]["pid"],
                original_runner_pid,
            )
            runner_module.cancel_run(self.root, run_id)
        finally:
            os.environ.pop("FAKE_SLEEP_SECONDS", None)

    def test_status_marks_stale_live_pid_lease_interrupted(self):
        import os
        import time

        from arena.manifest import create_run
        from arena.process import pid_start_token
        from arena.runner import status_run
        from arena.runtime.lease import write_lease

        run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        run.manifest["state"] = "RUNNING"
        run.manifest["run_state"] = "RUNNING"
        run.manifest["runner"] = {"pid": os.getpid(), "start_token": pid_start_token(os.getpid())}
        run.save_manifest()
        attempt = run.manifest["run_id"] + "-claude-1"
        write_lease(
            run.run_dir / "attempts" / attempt,
            run_id=run.manifest["run_id"],
            worker_id="claude",
            attempt_id=attempt,
            pid=os.getpid(),
            start_token=pid_start_token(os.getpid()),
            now=time.time() - 100,
        )
        status = status_run(self.root, run.manifest["run_id"])
        self.assertEqual(status["state"], "INTERRUPTED")
        run = __import__("arena.runner", fromlist=["load_run"]).load_run(self.root, run.manifest["run_id"])
        self.assertEqual(run.manifest["workers"]["claude"]["status"], "INTERRUPTED")
        self.assertFalse(run.manifest["workers"]["claude"]["cleanup_verified"])


if __name__ == "__main__":
    unittest.main()
