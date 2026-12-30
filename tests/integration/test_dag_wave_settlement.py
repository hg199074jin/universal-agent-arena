"""CR-014: a failed team/hybrid DAG wave must NOT skip settlement.

The old DAG branch returned early on DAG_WAVE_FAILED, so launched workers
never got WORKER_FINISHED, spawn-ticket settlement, workspace freezing, usage
records or a closed telemetry stream. Now the failure is recorded and every
launched worker still proceeds through the full settlement path; the run still
ends FAILED because the run-scoped integrity event vetoes eligibility.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import load_run, start_run, wait_run


ROOT = Path(__file__).resolve().parents[2]
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
REASONING_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_reasoning_agent.py"


class DagWaveSettlementTests(unittest.TestCase):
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
            # effort=high makes the reasoning fixture fail (FAKE_REASONING_FAIL).
            "codex": AgentConfig(command=str(REASONING_AGENT), enabled=True, model="zhipu/glm-5.4", effort="high"),
        }
        self.config.max_concurrency = 2
        self.config.capability_probe = False
        self.config.strategy = "team"

    def tearDown(self):
        os.environ.pop("FAKE_REASONING_FAIL", None)
        os.environ.pop("FAKE_REASONING_REASON", None)
        self.tmp.cleanup()

    def test_failed_wave_still_settles_tickets_and_closes_telemetry(self):
        os.environ["FAKE_REASONING_FAIL"] = "1"
        run_id = start_run(
            self.root, self.task, self.source, config=self.config, workspace_type="Document",
        )
        final = wait_run(self.root, run_id, timeout=60)
        self.assertEqual(final["state"], "FAILED", final)
        run = load_run(self.root, run_id)

        # The DAG failure is recorded as a run-scoped integrity event.
        self.assertIn(
            "DAG_WAVE_FAILED",
            [event.get("type") for event in run.manifest.get("integrity_events", [])],
        )
        # The failing worker really failed at the process level.
        self.assertEqual(run.manifest["workers"]["codex"]["status"], "FAILED")

        events = [
            json.loads(line)
            for line in (run.run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        kinds = [event["kind"] for event in events]

        # CR-014: WORKER_FINISHED is emitted for EVERY launched attempt —
        # including the failed one (previously the early return skipped all).
        finished_attempts = [
            event["payload"]["attempt_id"]
            for event in events if event["kind"] == "WORKER_FINISHED"
        ]
        launched_attempts = [
            worker.get("current_attempt_id")
            for worker in run.manifest["workers"].values()
            if worker.get("current_attempt_id")
        ]
        for attempt_id in launched_attempts:
            self.assertIn(attempt_id, finished_attempts)

        # Every durable cli spawn intent is settled by an EXTERNAL_RESULT.
        intents = {
            event["payload"]["operation_id"]
            for event in events
            if event["kind"] == "EXTERNAL_INTENT" and event["payload"].get("kind") == "cli"
        }
        settled = {
            event["payload"]["operation_id"]
            for event in events
            if event["kind"] == "EXTERNAL_RESULT"
            and event["payload"].get("operation_id", "").startswith("spawn:")
        }
        self.assertTrue(intents)
        self.assertEqual(intents, settled)

        # Telemetry was opened for the run and closed (file written).
        self.assertTrue((run.run_dir / "telemetry.jsonl").is_file())

        # Usage: each launched worker has its own per-attempt record.
        usage = [
            json.loads(line)
            for line in (run.run_dir / "usage.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        self.assertEqual(
            sorted(record["extra"]["worker_id"] for record in usage if record.get("scope") == "worker_attempt"),
            ["claude", "codex"],
        )


if __name__ == "__main__":
    unittest.main()
