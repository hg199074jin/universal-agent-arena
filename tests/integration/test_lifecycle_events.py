"""A03 integration: authoritative lifecycle events across a real fake-CLI run."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.judge_packet import freeze_verdict, reveal
from arena.runtime.events import replay
from arena.runner import cancel_run, load_run, start_run, wait_run
from arena.storage import catalog


FAKE_AGENT = Path(__file__).resolve().parents[1] / "fixtures" / "fake-cli" / "fake_agent.py"


class LifecycleEventTests(unittest.TestCase):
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

    def test_full_lifecycle_event_chain(self):
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        final = wait_run(self.root, run_id, timeout=20)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        self.assertEqual(final["run_state"], "JUDGING")
        events = replay(self.root / "runs" / run_id / "events.jsonl")
        kinds = [record.event["kind"] for record in events]
        for required in (
            "RUN_CREATED",
            "INPUT_FROZEN",
            "SLOT_ASSIGNED",
            "RUN_STATE_CHANGED",
            "ATTEMPT_CREATED",
            "EXTERNAL_INTENT",
            "WORKER_FINISHED",
            "EXTERNAL_RESULT",
            "RESULT_FROZEN",
            "TELEMETRY_SUMMARY",
            "RUN_STATE_CHANGED",
        ):
            self.assertIn(required, kinds)
        states = [record.payload.get("to") for record in events if record.event["kind"] == "RUN_STATE_CHANGED"]
        self.assertEqual(states[:4], ["PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING"])
        self.assertIn("CANDIDATES_FROZEN", states)
        self.assertIn("VERIFYING", states)
        self.assertIn("JUDGING", states)
        # The run is registered in the catalog and discoverable exactly once.
        self.assertEqual(catalog.discover_runs(self.root / "runs"), [run_id])

        run = load_run(self.root, run_id)
        freeze_verdict(run, "# Verdict\nSupported.\n", {"verdict": "PASS", "scores": {}})
        self.assertEqual(run.manifest["run_state"], "VERDICT_FROZEN")
        revealed = reveal(self.root, run_id)
        self.assertEqual(set(revealed["mapping"].values()), {"claude"})
        events = replay(self.root / "runs" / run_id / "events.jsonl")
        final_kinds = [record.event["kind"] for record in events]
        self.assertIn("VERDICT_FROZEN", final_kinds)
        self.assertIn("REVEALED", final_kinds)
        run = load_run(self.root, run_id)
        self.assertEqual(run.manifest["run_state"], "COMPLETED")
        self.assertEqual(run.manifest["blind_state"], "REVEALED")

    def test_cancel_records_terminal_event(self):
        import os

        os.environ["FAKE_MODE"] = "sleep"
        try:
            run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
            status = cancel_run(self.root, run_id)
        finally:
            os.environ.pop("FAKE_MODE", None)
        self.assertEqual(status["state"], "CANCELLED")
        events = replay(self.root / "runs" / run_id / "events.jsonl")
        terminal = [
            record for record in events
            if record.event["kind"] == "RUN_STATE_CHANGED" and record.payload.get("to") in {"CANCELLED", "INTERRUPTED"}
        ]
        self.assertTrue(terminal)


if __name__ == "__main__":
    unittest.main()
