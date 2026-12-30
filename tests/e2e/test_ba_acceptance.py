"""BA06/BA-T12 (automated portion) + BA-T13 regression via the real CLI.

Automated: CLI start/status/wait/verify --anchor/deliver/decision against a real
run directory. Manual (required before BA-T12 may be called PASS, per plan
§10): operator independent check of key conclusions/model/usage/test evidence —
this suite does NOT self-certify that part.
"""
import json
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARENA = ROOT / "scripts" / "arena.py"
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


class BaCliAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "notes.md").write_text("# Notes\nPayment due within 30 days.\n")
        (self.root / "TASK.md").write_text("# Task\nReturn the required JSON.\n")
        config_path = self.root / "ba-config.json"
        config = {
            "agents": {"claude": {"command": str(FAKE_AGENT), "enabled": True}},
            "strategy": "review",
        }
        config_path.write_text(json.dumps(config))

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, timeout=60):
        proc = subprocess.run(
            [sys.executable, str(ARENA), *args, "--root", str(self.root)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=timeout,
            cwd=str(ROOT),
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def test_cli_evidence_deliver_decision_flow(self):
        started = self.cli(
            "start",
            "--config", str(self.root / "ba-config.json"),
            "--task", str(self.root / "TASK.md"),
            "--input", str(self.source),
            "--workspace-type", "Document",
        )
        self.assertIn("run_id", started)
        run_id = started["run_id"]
        # wait needs --run-id style; use status polling instead
        import time

        deadline = time.monotonic() + 60
        final = None
        while time.monotonic() < deadline:
            status = self.cli("status", run_id)
            if status.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                final = status
                break
            time.sleep(0.5)
        self.assertIsNotNone(final, "run did not settle")
        self.assertEqual(final["state"], "AWAITING_JUDGE")

        evidence_manifest = json.loads(
            (self.root / "runs" / run_id / "evidence" / "manifest-summary.json").read_text()
        )
        anchor_id = json.loads(
            (self.root / "runs" / run_id / "evidence" / "anchors.json").read_text()
        )
        self.assertTrue(anchor_id)

        verified = self.cli("verify", run_id, "--anchor", next(iter(anchor_id)), "--excerpt", "Payment due within 30 days.")
        self.assertTrue(verified["results"])

        # A real preview requires the frozen scorecard naming the winner; the
        # CLI no longer fabricates a decisions-file sketch.
        judge_dir = self.root / "runs" / run_id / "judge"
        judge_dir.mkdir(parents=True, exist_ok=True)
        (judge_dir / "verdict.md").write_text("# Verdict\n")
        (judge_dir / "scorecard.json").write_text(json.dumps({"winner_slot": "A", "accuracy": 90}))

        plan = self.cli("deliver", run_id, "--mode", "plan")
        self.assertEqual(plan["mode"], "plan")
        self.assertIn("body_claims", plan)
        self.assertIn("validation", plan)

        decision = self.cli(
            "decision",
            run_id,
            "--claim", "c1",
            "--decision-type", "accept",
            "--reason", "supported by anchor evidence",
        )
        self.assertIn("decision_id", decision)

        executed = self.cli("deliver", run_id, "--mode", "execute", "--delivery-strategy", "winner")
        self.assertEqual(executed["state"], "READY")
        self.assertIn("version", executed)


if __name__ == "__main__":
    unittest.main()
