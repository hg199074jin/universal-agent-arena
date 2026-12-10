"""A03 integration: doctor diagnostics, projection rebuild, recovery, leftovers."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.manifest import create_run
from arena.runtime import recovery
from arena.runtime.events import append, replay
from arena.runner import start_run, wait_run
from arena.storage import catalog, projection


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "arena.py"
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class DoctorIntegrationTests(unittest.TestCase):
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

    def test_doctor_reports_registered_runs_and_rebuilds_index(self):
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        wait_run(self.root, run_id, timeout=20)
        result = subprocess.run(
            [sys.executable, str(CLI), "doctor", "--root", str(self.root), "--rebuild-index"],
            check=True,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        payload = json.loads(result.stdout)
        self.assertIn(run_id, payload["registered_runs"])
        self.assertEqual(payload["unregistered_leftovers"], [])
        self.assertEqual(payload["catalog"]["catalog"], "ok")
        self.assertEqual(payload["index_state"], "OK")
        runs = projection.indexed_runs(self.root / "runs" / "index.db")
        self.assertEqual([row["run_id"] for row in runs], [run_id])
        self.assertIn(runs[0]["run_state"], {"JUDGING", "VERDICT_FROZEN", "COMPLETED"})

    def test_unregistered_leftover_is_reported_never_scheduled(self):
        leftover = self.root / "runs" / "20260101-000000-orphan"
        leftover.mkdir(parents=True)
        (leftover / "manifest.json").write_text("{}")
        scan = recovery.scan_runs(self.root / "runs")
        self.assertEqual(scan["registered_runs"], [])
        self.assertEqual(scan["unregistered_leftovers"], ["20260101-000000-orphan"])

    def test_tombstoned_run_excluded_and_reported(self):
        run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        run_id = run.manifest["run_id"]
        first_hash = replay(run.run_dir / "events.jsonl")[0].event["sha256"]
        catalog.register_run(
            self.root / "runs", run_id, create_key=run.manifest["create_key"],
            initial_event_hash=first_hash, controlled_path=run_id,
        )
        catalog.tombstone_run(self.root / "runs", run_id, "operator delete")
        scan = recovery.scan_runs(self.root / "runs")
        self.assertEqual(scan["registered_runs"], [])
        self.assertEqual(scan["tombstoned_runs"], [run_id])

    def test_torn_tail_recovery_and_corrupt_line_fail_closed(self):
        run = create_run(self.root, task_sha256="b" * 64, workspace_type="Document")
        stream = run.run_dir / "events.jsonl"
        with stream.open("ab") as handle:
            handle.write(b'{"seq":99,"torn"')
        result = recovery.recover_run(self.root / "runs", run.manifest["run_id"])
        self.assertTrue(result["torn_tail_recovered"])
        records = replay(stream)
        self.assertEqual(records[-1].event["kind"], "RECOVERY_RECORDED")
        # A corrupt complete line must fail closed, not be truncated away.
        lines = stream.read_text().splitlines()
        event = json.loads(lines[0])
        event["payload"]["task_hash"] = "tampered"
        stream.write_text("\n".join([json.dumps(event)] + lines[1:]) + "\n")
        with self.assertRaises(Exception):
            recovery.recover_run(self.root / "runs", run.manifest["run_id"])


if __name__ == "__main__":
    unittest.main()
