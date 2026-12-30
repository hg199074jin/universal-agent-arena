"""S11/F-R05a: a worker reserves CLI + logical quota before it is launched.

RED: the spawn intent was written with no ``reserved`` counters and the ledger
was charged only at finalization, so an over-cap worker still launched and the
overrun was discovered afterwards. This is a real runner test: two workers, a
one-call strategy cap — exactly one may start, the other must be refused
BEFORE Popen, and the ledger must contain exactly the one launch.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import load_run, start_run, wait_run
from arena.runtime.events import replay


FAKE_AGENT = Path(__file__).resolve().parents[1] / "fixtures" / "fake-cli" / "fake_agent.py"


class WorkerPreReservationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n", encoding="utf-8")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n", encoding="utf-8")
        self.config = default_config()
        self.config.agents = {
            "claude": AgentConfig(command=str(FAKE_AGENT), enabled=True),
            "codex": AgentConfig(command=str(FAKE_AGENT), enabled=True),
        }
        self.config.max_concurrency = 2
        self.config.capability_probe = False
        # Two workers, one funded call: the second launch must be refused.
        self.config.strategy_budget = {"race": {"logical_calls": 1, "hard_cap": 1}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_the_funded_worker_launches_and_finalize_does_not_recharge(self):
        run_id = start_run(
            self.root, self.task, self.source, config=self.config, workspace_type="Document",
        )
        final = wait_run(self.root, run_id, timeout=30)
        self.assertIn(final["state"], {"AWAITING_JUDGE", "FAILED"}, final)
        run = load_run(self.root, run_id)
        workers = run.manifest["workers"]
        launched = [wid for wid, worker in workers.items() if worker.get("status") == "SUCCESS"]
        refused = [
            wid for wid, worker in workers.items()
            if worker.get("reason") == "budget_refused"
        ]
        self.assertEqual(len(launched), 1, workers)
        self.assertEqual(len(refused), 1, workers)
        self.assertFalse(workers[refused[0]].get("current_attempt_id") is None)
        self.assertTrue(workers[refused[0]]["launch_refusal_detail"])

        events = [record.event for record in replay(run.run_dir / "events.jsonl")]
        spawn_intents = [
            event for event in events
            if event["kind"] == "EXTERNAL_INTENT" and event["payload"].get("kind") == "cli"
        ]
        self.assertEqual(len(spawn_intents), 1, spawn_intents)
        self.assertEqual(spawn_intents[0]["payload"]["reserved"],
                         {"cli_invocations": 1, "logical_stage_calls": 1})
        spawn_results = [
            event for event in events
            if event["kind"] == "EXTERNAL_RESULT"
            and event["payload"].get("operation_id", "").startswith("spawn:")
        ]
        self.assertEqual(len(spawn_results), 1, spawn_results)
        self.assertEqual(spawn_results[0]["payload"]["status"], "success")
        refusals = [
            event for event in events if event["kind"] == "WORKER_LAUNCH_REFUSED"
        ]
        self.assertEqual(len(refusals), 1, refusals)

        ledger = json.loads((run.run_dir / "budget-ledger.json").read_text())
        self.assertEqual(ledger["logical_stage_calls"], 1)
        self.assertEqual(ledger["cli_invocations"], 1)
        self.assertEqual(ledger["api_requests"], 0)

        usage = [json.loads(line) for line in (run.run_dir / "usage.jsonl").read_text().splitlines() if line]
        self.assertEqual(len(usage), 1)
        self.assertEqual(usage[0]["cli_invocations"], 1)


if __name__ == "__main__":
    unittest.main()
