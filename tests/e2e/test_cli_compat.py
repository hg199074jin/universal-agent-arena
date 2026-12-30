"""T29: CLI-only compatibility across the full command surface (no Web dependency)."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "arena.py"
FAKE = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent_findings.py"


class CliCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = self.root / "config.json"
        self.config.write_text(json.dumps({"agents": {"claude": {"command": str(FAKE), "enabled": True}}}))

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, check=True):
        result = subprocess.run(
            [sys.executable, str(CLI), *args, "--root", str(self.root)],
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
            timeout=120,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return result

    def test_full_cli_flow_without_web(self):
        started = json.loads(self.cli("start", "--task", str(self.task), "--input", str(self.source),
                                     "--workspace-type", "Document", "--config", str(self.config)).stdout)
        run_id = started["run_id"]
        self.assertIn("status", started)
        status = json.loads(self.cli("status", run_id).stdout)
        self.assertIn("state", status)
        # 90s (was 30): the runner lifecycle (fake agent + verification + judge
        # packet) needs headroom under machine load — at 30s the wait returned a
        # mid-flight state (RESULTS_FROZEN/CANDIDATES_FROZEN) instead of the
        # terminal AWAITING_JUDGE. The product is unchanged; patience was the bug.
        final = json.loads(self.cli("wait", run_id, "--timeout", "90").stdout)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        blind_map = json.loads((self.root / "runs" / run_id / "blind-map.json").read_text())
        slot = next(iter(blind_map))
        verified = json.loads(self.cli("verify", run_id, "--slot", slot, "--finding", "F-1").stdout)
        self.assertEqual(verified["status"], "verified")
        verdict = self.root / "verdict.md"
        scorecard = self.root / "scorecard.json"
        verdict.write_text("# Verdict\nSupported.\n")
        scorecard.write_text(json.dumps({"verdict": "PASS"}))
        self.cli("freeze", run_id, "--verdict", str(verdict), "--scorecard", str(scorecard))
        revealed = json.loads(self.cli("reveal", run_id).stdout)
        self.assertEqual(set(revealed["mapping"].values()), {"claude"})
        # Doctor stays read-only unless explicitly asked to rebuild.
        doctor = json.loads(self.cli("doctor").stdout)
        self.assertIn(run_id, doctor["registered_runs"])
        self.assertEqual(doctor["index_state"], "MISSING")
        rebuilt = json.loads(self.cli("doctor", "--rebuild-index").stdout)
        self.assertEqual(rebuilt["index_state"], "OK")

    def test_slot_flags_and_error_exit_codes(self):
        result = self.cli("cancel", "missing-run", "--slot", "A", check=False)
        self.assertNotEqual(result.returncode, 0)
        result = self.cli("replay", "missing-run", "--slot", "Z", check=False)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
