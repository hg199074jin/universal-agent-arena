"""A04: single-slot cancel/replay semantics (T17/T18)."""
import json
import os
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import (
    SlotError,
    _auto_downgrade_once,
    cancel_run,
    cancel_slot,
    load_run,
    replay_slot,
    start_run,
    wait_run,
)


ROOT = Path(__file__).resolve().parents[2]
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
TOGGLE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent_toggle.py"
REASONING_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_reasoning_agent.py"


class SlotOperationTests(unittest.TestCase):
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
        os.environ.pop("FAKE_TOGGLE", None)
        os.environ.pop("FAKE_MODE", None)

    def tearDown(self):
        os.environ.pop("FAKE_TOGGLE", None)
        os.environ.pop("FAKE_MODE", None)
        os.environ.pop("FAKE_SLEEP_SECONDS", None)
        os.environ.pop("FAKE_CLAUDE_SLEEP_SECONDS", None)
        os.environ.pop("FAKE_REASONING_FAIL", None)
        os.environ.pop("FAKE_REASONING_REASON", None)
        os.environ.pop("MAGPIE_USAGE_PATH", None)
        self.tmp.cleanup()

    def start(self):
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        return run_id, wait_run(self.root, run_id, timeout=20)

    def slot_of(self, run_id, worker_id):
        run = load_run(self.root, run_id)
        return next(slot for slot, worker in run.slot_to_worker.items() if worker == worker_id)

    def configure_auto_downgrade(self):
        self.config.agents = {
            "codex": AgentConfig(
                command=str(REASONING_AGENT),
                enabled=True,
                model="zhipu/glm-5.4",
                effort="high",
            )
        }
        self.config.max_concurrency = 1
        self.config.effort_downgrade = {
            "mode": "business",
            "authorized": True,
            "authorization_ref": "synthetic-auto-downgrade",
            "max_auto_downgrades": 1,
            "allowed_reason_codes": ["reasoning_timeout"],
        }
        usage = self.root / "magpie-usage.jsonl"
        now = datetime.now(timezone.utc).isoformat()
        rows = [
            {"t": now, "session": "synthetic-reasoning-high", "asked_effort": "high", "effort": "high", "served": "glm-5.4", "in": 10, "out": 2},
            {"t": now, "session": "synthetic-reasoning-low", "asked_effort": "low", "effort": "low", "served": "glm-5.4", "in": 10, "out": 2},
        ]
        usage.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        os.environ["MAGPIE_USAGE_PATH"] = str(usage)

    def event_kinds(self, run_id):
        from arena.runtime.events import replay

        run = load_run(self.root, run_id)
        return [record.event["kind"] for record in replay(run.run_dir / "events.jsonl")]

    def test_auto_downgrade_runs_once_and_freezes_new_attempt(self):
        self.configure_auto_downgrade()
        os.environ["FAKE_REASONING_FAIL"] = "1"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        final = wait_run(self.root, run_id, timeout=30)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        run = load_run(self.root, run_id)
        worker = run.manifest["workers"]["codex"]
        self.assertTrue(worker["downgraded"])
        self.assertEqual(worker["model_evidence"]["requested"]["effort"], "low")
        self.assertTrue(worker["model_evidence"]["verification"]["business_usable"])
        self.assertTrue(worker["current_attempt_id"].endswith("-2"))
        old_attempt = worker["current_attempt_id"].rsplit("-", 1)[0] + "-1"
        self.assertTrue((run.run_dir / "attempts" / old_attempt).exists())
        kinds = self.event_kinds(run_id)
        self.assertIn("AUTO_DOWNGRADE_COMPLETED", kinds)
        self.assertNotIn("AUTO_DOWNGRADE_SKIPPED", kinds)
        self.assertTrue((run.run_dir / "judge" / "packet" / "candidate-A" / "result.json").is_file())

    def test_auto_downgrade_does_not_trigger_for_auth_failure(self):
        self.configure_auto_downgrade()
        os.environ["FAKE_REASONING_FAIL"] = "1"
        os.environ["FAKE_REASONING_REASON"] = "authentication failed"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        wait_run(self.root, run_id, timeout=30)
        run = load_run(self.root, run_id)
        self.assertFalse(run.manifest["workers"]["codex"].get("downgraded", False))
        self.assertTrue(run.manifest["workers"]["codex"]["current_attempt_id"].endswith("-1"))
        self.assertNotIn("AUTO_DOWNGRADE_COMPLETED", self.event_kinds(run_id))

    def test_auto_downgrade_skips_when_budget_cannot_start_replay(self):
        self.configure_auto_downgrade()
        self.config.strategy_budget["race"]["logical_calls"] = 1
        self.config.strategy_budget["race"]["hard_cap"] = 1
        os.environ["FAKE_REASONING_FAIL"] = "1"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        wait_run(self.root, run_id, timeout=30)
        run = load_run(self.root, run_id)
        self.assertFalse(run.manifest["workers"]["codex"].get("downgraded", False))
        self.assertTrue(run.manifest["workers"]["codex"]["current_attempt_id"].endswith("-1"))
        self.assertIn("AUTO_DOWNGRADE_SKIPPED", self.event_kinds(run_id))

    def test_auto_downgrade_requires_verified_cleanup_without_new_attempt(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        self.configure_auto_downgrade()
        self.config.effort_downgrade["max_auto_downgrades"] = 0
        os.environ["FAKE_REASONING_FAIL"] = "1"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        wait_run(self.root, run_id, timeout=30)
        run = load_run(self.root, run_id)
        worker = run.manifest["workers"]["codex"]
        self.assertTrue(worker.get("cleanup_verified"))
        self.assertTrue(worker["current_attempt_id"].endswith("-1"))
        self.config.effort_downgrade["max_auto_downgrades"] = 1
        attempts_before = sorted(path.name for path in (run.run_dir / "attempts").iterdir())
        events_path = run.run_dir / "events.jsonl"
        events_before = events_path.read_text(encoding="utf-8")
        for mode in ("false", "missing"):
            if mode == "false":
                worker["cleanup_verified"] = False
            else:
                worker.pop("cleanup_verified", None)
            with patch("arena.runner.replay_slot") as replay:
                _auto_downgrade_once(
                    run,
                    self.root,
                    self.config,
                    [SimpleNamespace(worker_id="codex")],
                )
                replay.assert_not_called()
            self.assertEqual(
                sorted(path.name for path in (run.run_dir / "attempts").iterdir()),
                attempts_before,
            )
            self.assertEqual(events_path.read_text(encoding="utf-8"), events_before)

    def test_replay_one_slot_creates_new_attempt_and_preserves_old(self):
        # A10: replay is allowed while the run is RUNNING, before CANDIDATES_FROZEN.
        os.environ["FAKE_TOGGLE"] = "fail"  # codex fails fast
        os.environ["FAKE_CLAUDE_SLEEP_SECONDS"] = "30"  # claude keeps the run RUNNING
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        slot = self.slot_of(run_id, "codex")
        deadline = time.time() + 15
        run = load_run(self.root, run_id)
        while time.time() < deadline:
            run = load_run(self.root, run_id)
            if run.manifest["workers"]["codex"]["status"] in {"SUCCESS", "FAILED"} and "reason" in run.manifest["workers"]["codex"]:
                break
            time.sleep(0.1)
        self.assertIn(run.manifest["workers"]["codex"]["status"], {"SUCCESS", "FAILED"})
        self.assertEqual(run.manifest.get("run_state"), "RUNNING")
        old_attempt = run.manifest["workers"]["codex"].get("current_attempt_id")

        os.environ.pop("FAKE_TOGGLE", None)
        os.environ.pop("FAKE_CLAUDE_SLEEP_SECONDS", None)
        result = replay_slot(self.root, run_id, slot)
        self.assertEqual(result["attempt_no"], 2)
        self.assertEqual(result["worker_state"], "SUCCESS")
        # CR-015: the sibling claude is still RUNNING, so finalize is deferred
        # — no premature quorum behind a live worker; eligibility is computed
        # by the normal run finalization instead.
        self.assertTrue(result.get("finalize_deferred"))
        self.assertIsNone(result["quorum"])
        run = load_run(self.root, run_id)
        self.assertIsNone(run.manifest["workers"]["codex"]["eligible"])
        self.assertEqual(run.manifest["workers"]["codex"]["current_attempt_id"], result["attempt_id"])
        self.assertNotEqual(result["attempt_id"], old_attempt)
        # Old attempt is preserved (previous view copy or original attempt dir).
        preserved = run.run_dir / "attempts" / old_attempt / "previous-view"
        self.assertTrue(preserved.exists())
        # Events record the replay without rewriting history.
        from arena.runtime.events import replay as replay_events

        kinds = [record.event["kind"] for record in replay_events(run.run_dir / "events.jsonl")]
        self.assertIn("REPLAY_REQUESTED", kinds)
        # CR-015: with the sibling still RUNNING the finalize is deferred — no
        # premature RESULT_FROZEN behind a live worker (it is emitted by the
        # normal run finalization once every attempt is terminal).
        self.assertNotIn("RESULT_FROZEN", kinds)
        cancel_run(self.root, run_id)

    def test_replay_is_refused_after_candidates_frozen(self):
        run_id, final = self.start()
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        slot = self.slot_of(run_id, "claude")
        with self.assertRaises(Exception) as ctx:
            replay_slot(self.root, run_id, slot)
        self.assertIn("not replayable", str(ctx.exception))

    def test_authorized_effort_downgrade_replay_preserves_original_attempt(self):
        self.config.agents["codex"].model = "zhipu/glm-5.4"
        self.config.agents["codex"].effort = "high"
        self.config.agents["codex"].command = str(REASONING_AGENT)
        self.config.effort_downgrade = {
            "mode": "business",
            "authorized": True,
            "authorization_ref": "synthetic-issue-9",
            "max_auto_downgrades": 1,
            "allowed_reason_codes": ["reasoning_timeout"],
        }
        os.environ["FAKE_REASONING_FAIL"] = "1"
        os.environ["FAKE_CLAUDE_SLEEP_SECONDS"] = "30"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        slot = self.slot_of(run_id, "codex")
        deadline = time.time() + 15
        run = load_run(self.root, run_id)
        while time.time() < deadline:
            run = load_run(self.root, run_id)
            if run.manifest["workers"]["codex"]["status"] in {"SUCCESS", "FAILED"} and "reason" in run.manifest["workers"]["codex"]:
                break
            time.sleep(0.1)
        run = load_run(self.root, run_id)
        old_attempt = run.manifest["workers"]["codex"].get("current_attempt_id")
        from arena.runtime.events import replay as replay_events
        from arena.runtime import lifecycle

        if not any(
            record.event["kind"] == "WORKER_FINISHED"
            and record.payload.get("attempt_id") == old_attempt
            for record in replay_events(run.run_dir / "events.jsonl")
        ):
            with self.assertRaisesRegex(SlotError, "terminal WORKER_FINISHED"):
                replay_slot(
                    self.root,
                    run_id,
                    slot,
                    effort_override="low",
                    downgrade_context={
                        "reason_code": "reasoning_timeout",
                        "authorization_ref": "synthetic-issue-9",
                        "evidence": {"attempt_id": old_attempt},
                    },
                )
            # The sleeping sibling keeps result aggregation open in this
            # fixture; record the terminal outcome the runner will emit so the
            # downgrade gate is exercised against an authoritative event.
            lifecycle.append_run_event(
                run,
                "WORKER_FINISHED",
                {
                    "attempt_id": old_attempt,
                    "status": "FAILED",
                    "reason": "reasoning_timeout: synthetic reasoning token cap",
                    "exit_code": 1,
                    "cleanup_verified": True,
                },
                key=f"test-worker-finished:{old_attempt}",
                slot=slot,
                attempt_id=old_attempt,
            )
        old_attempt_dir = run.run_dir / "attempts" / old_attempt
        (old_attempt_dir / "stdout.raw").write_text(
            "reasoning_timeout: synthetic reasoning token cap\n",
            encoding="utf-8",
        )
        (old_attempt_dir / "model-evidence.json").write_text(json.dumps({
            "observed": {"model": "glm-5.4", "effort": "high", "source": "magpie_usage_log"},
            "magpie_correlation": {
                "status": "matched",
                "served_efforts": ["high"],
                "models": ["glm-5.4"],
                "efforts_complete": True,
                "models_complete": True,
            },
        }), encoding="utf-8")
        downgrade_context = {
            "reason_code": "reasoning_timeout",
            "authorization_ref": "synthetic-issue-9",
            "evidence": {
                "attempt_id": old_attempt,
                "reason_code": "reasoning_timeout",
                "log_ref": "stdout.raw",
                "log_excerpt": "reasoning_timeout: synthetic reasoning token cap",
            },
        }
        worker_snapshot = run.manifest["workers"]["codex"]
        self.assertTrue(worker_snapshot.get("cleanup_verified"))
        attempts_before = sorted(path.name for path in (run.run_dir / "attempts").iterdir())
        events_path = run.run_dir / "events.jsonl"
        events_before = events_path.read_text(encoding="utf-8")
        for mode in ("false", "missing"):
            if mode == "false":
                worker_snapshot["cleanup_verified"] = False
            else:
                worker_snapshot.pop("cleanup_verified", None)
            run.save_manifest()
            with self.assertRaisesRegex(SlotError, "cleanup"):
                replay_slot(
                    self.root,
                    run_id,
                    slot,
                    effort_override="low",
                    downgrade_context=downgrade_context,
                )
        gated = load_run(self.root, run_id)
        self.assertEqual(gated.manifest["workers"]["codex"]["current_attempt_id"], old_attempt)
        self.assertEqual(
            sorted(path.name for path in (run.run_dir / "attempts").iterdir()),
            attempts_before,
        )
        self.assertEqual(events_path.read_text(encoding="utf-8"), events_before)
        worker_snapshot["cleanup_verified"] = True
        run.save_manifest()
        evidence_path = old_attempt_dir / "model-evidence.json"
        evidence_text = evidence_path.read_text(encoding="utf-8")
        mismatch = json.loads(evidence_text)
        mismatch["observed"]["model"] = "different-model"
        mismatch["magpie_correlation"]["models"] = ["different-model"]
        evidence_path.write_text(json.dumps(mismatch), encoding="utf-8")
        with self.assertRaisesRegex(SlotError, "model"):
            replay_slot(
                self.root,
                run_id,
                slot,
                effort_override="low",
                downgrade_context=downgrade_context,
            )
        evidence_path.write_text(evidence_text, encoding="utf-8")
        os.environ.pop("FAKE_REASONING_FAIL", None)
        os.environ.pop("FAKE_CLAUDE_SLEEP_SECONDS", None)
        with self.assertRaises(SlotError):
            replay_slot(
                self.root,
                run_id,
                slot,
                effort_override="low",
                downgrade_context={
                    "reason_code": "reasoning_timeout",
                    "authorization_ref": "synthetic-issue-9",
                    "evidence": {"attempt_id": "wrong-attempt"},
                },
            )
        with self.assertRaises(SlotError):
            replay_slot(
                self.root,
                run_id,
                slot,
                effort_override="low",
                downgrade_context={
                    "reason_code": "reasoning_timeout",
                    "authorization_ref": "synthetic-issue-9",
                    "evidence": {
                        "attempt_id": old_attempt,
                        "reason_code": "reasoning_timeout",
                        "log_ref": "model-evidence.json",
                        "log_excerpt": "reasoning_timeout",
                    },
                },
            )
        result = replay_slot(
            self.root,
            run_id,
            slot,
            effort_override="low",
            downgrade_context=downgrade_context,
        )
        self.assertEqual(result["attempt_no"], 2)
        run = load_run(self.root, run_id)
        worker = run.manifest["workers"]["codex"]
        self.assertTrue(worker["downgraded"])
        self.assertEqual(worker["model_evidence"]["requested"]["effort"], "low")
        self.assertFalse(worker["model_evidence"]["verification"]["strict_rank_eligible"])
        self.assertTrue((run.run_dir / "attempts" / old_attempt).exists())
        cancel_run(self.root, run_id)

    def test_replay_after_verdict_freeze_is_refused(self):
        from arena.judge_packet import freeze_verdict

        run_id, final = self.start()
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        slot = self.slot_of(run_id, "claude")
        run = load_run(self.root, run_id)
        freeze_verdict(run, "# Verdict\nok\n", {"verdict": "PASS"})
        with self.assertRaises(Exception):
            replay_slot(self.root, run_id, slot)

    def test_cancel_one_slot_leaves_other_running(self):
        os.environ["FAKE_MODE"] = "sleep"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        pids_path = self.root / "runs" / run_id / "worker-pids.json"
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                if len(json.loads(pids_path.read_text())) >= 2:
                    break
            except (FileNotFoundError, json.JSONDecodeError):
                pass
            time.sleep(0.1)
        slot = self.slot_of(run_id, "claude")
        result = cancel_slot(self.root, run_id, slot)
        self.assertEqual(result["state"], "CANCELLED")
        self.assertTrue(result["cleanup_verified"])
        run = load_run(self.root, run_id)
        self.assertEqual(run.manifest["workers"]["claude"]["status"], "CANCELLED")
        self.assertIn(run.manifest["workers"]["codex"]["status"], {"PENDING", "RUNNING"})
        self.assertNotIn(run.manifest["state"], {"CANCELLED", "FAILED", "INTERRUPTED"})
        # Idempotent repeat.
        again = cancel_slot(self.root, run_id, slot)
        self.assertEqual(again["state"], "CANCELLED")
        cancel_run(self.root, run_id)

    def test_unknown_slot_is_rejected(self):
        run_id, _ = self.start()
        with self.assertRaises(Exception):
            cancel_slot(self.root, run_id, "Z")
        with self.assertRaises(Exception):
            replay_slot(self.root, run_id, "Z")


if __name__ == "__main__":
    unittest.main()
