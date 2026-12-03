"""BB02/BB-T05/T08 integration: a Deep run records the ordered flow and
freeze refuses without completed Deep + recorded arbitration."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.judge_packet import JudgePacketError, freeze_verdict
from arena.manifest import Run, create_run
from arena.runner import start_run, wait_run


class DeepFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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

    def test_deep_run_records_deep_events(self):
        run_id = start_run(
            self.root, self.task, self.source, self.config, review_depth="Deep"
        )
        final = wait_run(self.root, run_id, timeout=30)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        events = [
            json.loads(line)
            for line in (self.root / "runs" / run_id / "events.jsonl").read_text().splitlines()
        ]
        kinds = [event["kind"] for event in events]
        self.assertIn("DEEP_REVIEW_COMPLETED", kinds)
        self.assertEqual(kinds.count("BASELINE_FROZEN"), 1)

    def _judging_run(self, review_record):
        run = create_run(
            self.root,
            task_sha256="x" * 64,
            workspace_type="Document",
            config=self.config,
            review_depth="Deep",
        )
        run.run_dir.mkdir(parents=True, exist_ok=True)
        run.manifest["strategy"] = "review"
        run.manifest["review"] = review_record
        run.manifest["run_state"] = "JUDGING"
        run.save_manifest()
        (run.run_dir / "progress-map.json").write_text(json.dumps({"A": "claude"}))
        judge = run.run_dir / "judge"
        (judge / "packet").mkdir(parents=True)
        (judge / "packet-hash.json").write_text('{"sha256": "f" * 64}')
        (run.run_dir / "blind-map.json").write_text('{"sealed": true}')
        (run.run_dir / "events.jsonl").write_text("")
        return run

    def test_freeze_refuses_without_completed_deep(self):
        run = self._judging_run({"completed": True, "deep": {"completed": False, "arbitration_recorded": False}})
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("Deep", str(ctx.exception))

    def test_freeze_refuses_without_arbitration(self):
        run = self._judging_run({"completed": True, "deep": {"completed": True, "arbitration_recorded": False}})
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("ARBITRATION_PENDING", str(ctx.exception))

    def test_freeze_succeeds_with_completed_deep(self):
        run = self._judging_run({"completed": True, "deep": {"completed": True, "arbitration_recorded": True}})
        freeze_verdict(run, "verdict", {})
        events = [json.loads(line) for line in (run.run_dir / "events.jsonl").read_text().splitlines()]
        verdict_event = next(event for event in events if event["kind"] == "VERDICT_FROZEN")
        self.assertIn("arbitration_hash", verdict_event["payload"])
        self.assertIn("judge_reviews_hash", verdict_event["payload"])
        self.assertIn("baseline_hash", verdict_event["payload"])


if __name__ == "__main__":
    unittest.main()
