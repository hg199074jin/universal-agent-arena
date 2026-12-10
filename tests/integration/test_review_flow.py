"""BA03/BA-T08 integration: strategy=review records REVIEW_COMPLETED and
freeze refuses without it (R11a); deterministic failure cannot be voted over."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.judge_packet import JudgePacketError, freeze_verdict
from arena.manifest import Run, create_run
from arena.runner import start_run, wait_run


class ReviewFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = default_config()
        self.config.strategy = "review"
        self.config.agents = {
            "claude": AgentConfig(command=str(Path("tests/fixtures/fake-cli/fake_agent.py").resolve()), enabled=True),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_review_strategy_records_incomplete_without_an_evaluator(self):
        # F-R01: a run with NO judge adapter must never report a completed
        # review — the old contract (deterministic checks only => completed)
        # is exactly the defect. The event is still recorded, honestly.
        run_id = start_run(self.root, self.task, self.source, self.config)
        final = wait_run(self.root, run_id, timeout=25)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        events = [json.loads(line) for line in (self.root / "runs" / run_id / "events.jsonl").read_text().splitlines()]
        kinds = [event["kind"] for event in events]
        self.assertIn("REVIEW_COMPLETED", kinds)
        review_event = next(event for event in events if event["kind"] == "REVIEW_COMPLETED")
        self.assertEqual(review_event["visibility"], "private")
        self.assertFalse(review_event["payload"]["completed"])
        self.assertIn("evaluator", str(review_event["payload"]["reason"]).lower())
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertFalse(manifest["review"]["completed"])
        self.assertIsNone(manifest["review"]["rank"], "review never ranks")

    def _fake_judging_run(self, review_record):
        run = create_run(self.root, task_sha256="x" * 64, workspace_type="Document", config=self.config, review_depth="Standard")
        run.run_dir.mkdir(parents=True, exist_ok=True)
        run.manifest["strategy"] = "review"
        run.manifest["review"] = review_record
        run.manifest["run_state"] = "JUDGING"
        run.save_manifest()
        (run.run_dir / "progress-map.json").write_text(json.dumps({"A": "claude"}))
        judge = run.run_dir / "judge"
        (judge / "packet").mkdir(parents=True)
        (judge / "packet-hash.json").write_text('{"sha256": "f" * 64}')
        (run.run_dir / "events.jsonl").write_text("")
        return run

    def test_freeze_refuses_without_review_record(self):
        run = self._fake_judging_run({})
        (run.run_dir / "manifest.json").write_text(json.dumps(run.manifest))
        (run.run_dir / "progress-map.json").write_text(json.dumps({"A": "claude"}))
        (run.run_dir / "events.jsonl").write_text("")
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("REVIEW_INCOMPLETE", str(ctx.exception))

    def test_deterministic_failure_cannot_be_frozen(self):
        run = self._fake_judging_run({"completed": True, "deterministic_failure": True})
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("DETERMINISTIC_FAILURE", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
