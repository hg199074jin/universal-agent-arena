"""BA05/BA-T11: end-to-end Build run with >=2 workers reaches the judge packet."""
import json
import os
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import start_run, wait_run

ROOT = Path(__file__).resolve().parents[2]
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class BuildRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self._git("init", "-q")
        self._git("config", "user.name", "Arena")
        self._git("config", "user.email", "arena@example.com")
        (self.repo / "module.py").write_text("def total(rows):\n    return sum(rows)\n")
        self._git("add", "module.py")
        self._git("commit", "-qm", "init")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        os.environ["FAKE_BUILD"] = "1"

    def tearDown(self):
        os.environ.pop("FAKE_BUILD", None)
        self.tmp.cleanup()

    def _git(self, *args):
        subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True)

    def test_build_run_with_two_workers_reaches_awaiting_judge(self):
        config = default_config()
        config.agents = {
            "claude": AgentConfig(command=str(FAKE_AGENT), enabled=True),
            "codex": AgentConfig(command=str(FAKE_AGENT), enabled=True),
        }
        config.acceptance_argv = [sys.executable, "-c", "print('ok')"]
        run_id = start_run(self.root, self.task, self.repo, config, workspace_type="Build")
        final = wait_run(self.root, run_id, timeout=60)
        self.assertEqual(final["state"], "AWAITING_JUDGE", final)
        events = [
            json.loads(line)
            for line in (self.root / "runs" / run_id / "events.jsonl").read_text().splitlines()
        ]
        kinds = [event["kind"] for event in events]
        self.assertIn("INGEST_FROZEN", kinds)
        self.assertGreaterEqual(kinds.count("BUILD_POSTRUN_VERIFIED"), 1)
        for event in events:
            if event["kind"] == "BUILD_POSTRUN_VERIFIED":
                self.assertEqual(event["payload"]["isolated_post_run"], True)
                self.assertEqual(event["visibility"], "private")


if __name__ == "__main__":
    unittest.main()
