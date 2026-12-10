import json
import os
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import cancel_run, load_run, start_run, status_run, wait_run


FAKE_AGENT = Path(__file__).resolve().parents[1] / "fixtures" / "fake-cli" / "fake_agent.py"


class RunnerLifecycleTests(unittest.TestCase):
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
        os.environ.pop("FAKE_MODE", None)
        os.environ.pop("FAKE_INVALID", None)
        self.tmp.cleanup()

    def test_start_status_wait_complete_without_identity_leak(self):
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        status = status_run(self.root, run_id)
        self.assertNotIn("claude", json.dumps(status))
        final = wait_run(self.root, run_id, timeout=15)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        run = load_run(self.root, run_id)
        self.assertEqual(run.manifest["workers"]["claude"]["status"], "SUCCESS")
        self.assertTrue((run.run_dir / "workers/claude/snapshot/result.json").exists())

    def test_manifest_records_source_and_input_manifest_for_judge(self):
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        run = load_run(self.root, run_id)
        self.assertEqual(run.manifest["source_root"], str(self.source.resolve()))
        self.assertIn("input.md", run.manifest["input_manifest"]["files"])
        cancel_run(self.root, run_id)

    def test_cancel_terminates_runner_and_marks_cancelled(self):
        os.environ["FAKE_MODE"] = "sleep"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        status = cancel_run(self.root, run_id)
        self.assertEqual(status["state"], "CANCELLED")
        run = load_run(self.root, run_id)
        self.assertEqual(run.manifest["workers"]["claude"]["status"], "CANCELLED")

    def test_no_valid_candidate_finishes_failed_not_interrupted(self):
        os.environ["FAKE_INVALID"] = "1"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        final = wait_run(self.root, run_id, timeout=15)
        self.assertEqual(final["state"], "FAILED")
        run = load_run(self.root, run_id)
        self.assertEqual(run.manifest["quorum"]["status"], "FAILED_NO_VALID_CANDIDATE")

    def test_missing_cli_is_marked_missing_not_interrupted(self):
        self.config.agents = {"claude": AgentConfig(command="/definitely/missing/claude", enabled=True)}
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        final = wait_run(self.root, run_id, timeout=10)
        self.assertEqual(final["state"], "FAILED")
        run = load_run(self.root, run_id)
        self.assertEqual(run.manifest["workers"]["claude"]["status"], "MISSING")

    def test_wait_timeout_does_not_cancel(self):
        os.environ["FAKE_MODE"] = "sleep"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        status = wait_run(self.root, run_id, timeout=1)
        self.assertEqual(status["state"], "RUNNING")
        cancel_run(self.root, run_id)


if __name__ == "__main__":
    unittest.main()
