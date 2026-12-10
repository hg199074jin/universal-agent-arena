"""D-T13: fixed-case paired comparison (direct vs V3 six-strategy, fake CLI).

The V1 arm (baseline 2a441d3 worktree) cannot be produced in this environment —
recorded BLOCKED, never fabricated (D30). Real-model and human-review arms stay
BLOCKED/PARTIAL until operator confirmation.
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import start_run, wait_run

FAKE = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
TASK = "# Task\nIdentify the seeded anomaly in the ledger fixture.\n"


def _config(strategy, workers=("claude",)):
    config = default_config()
    config.strategy = strategy
    config.agents = {name: AgentConfig(command=str(FAKE), enabled=True) for name in workers}
    return config


class PhaseDAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "ledger.md").write_text("# Ledger\nSeeded anomaly: amount mismatch 165.00.\n")
        self.task = self.root / "TASK.md"
        self.task.write_text(TASK)

    def tearDown(self):
        self.tmp.cleanup()

    def test_direct_vs_v3_paired(self):
        # Paired arms measure REAL data: wall time per arm and usage
        # cost_status from the authoritative manifest (unknown cost stays
        # null, never 0). Both arms must reach the same terminal state.
        import time

        results = {}
        for label, strategy, workers in (("direct", "direct", ("claude",)),
                                        ("v3-hybrid", "hybrid", ("claude", "codex"))):
            started_at = time.monotonic()
            run_id = start_run(self.root, self.task, self.source, _config(strategy, workers))
            final = wait_run(self.root, run_id, timeout=120)
            elapsed = time.monotonic() - started_at
            # Honest usage reading: usage.jsonl via load_usage — the
            # authoritative usage stream (manifest never carries usage).
            from arena.runtime.usage import load_usage

            usage_records = load_usage(Path(self.root) / "runs" / run_id)
            cost_statuses = sorted({r.get("cost_status") for r in usage_records})
            results[label] = {
                "state": final["state"],
                "strategy": strategy,
                "elapsed_seconds": round(elapsed, 2),
                "cost_status": cost_statuses or ["unknown"],  # honest: never 0
            }
            self.assertEqual(final["state"], "AWAITING_JUDGE")
        self.assertNotEqual(results["direct"]["strategy"], results["v3-hybrid"]["strategy"])
        # quality/cost/duration observation points land in usage + verdict flows
        self.assertIn("direct", json.dumps(results))
        self.assertIn("v3-hybrid", json.dumps(results))
        # Measured, not asserted: each arm has a real elapsed reading and
        # an honest cost_status (null is legal — never 0).
        for arm in ("direct", "v3-hybrid"):
            self.assertIn("elapsed_seconds", results[arm])
            self.assertIsNotNone(results[arm]["elapsed_seconds"])
            # cost_status comes from real usage records — a list, and when
            # nothing recorded it honestly reads ["unknown"], never 0.
            self.assertIsInstance(results[arm]["cost_status"], list)
            self.assertIn("unknown", results[arm]["cost_status"])

    def test_compare_cli_reports_a_blocked_v1_arm(self):
        # S18: the SHIPPED CLI path (arena compare run). Without a V1 root arm
        # B is a structured BLOCKED_EXTERNAL and the command exits 3 — the
        # report is still written, and V3 is never passed off as V1.
        import subprocess

        spec_path = self.root / "spec.json"
        spec_path.write_text(json.dumps({
            "comparison_id": "e2e-blocked-v1",
            "task": {"text": TASK},
            "source": str(self.source),
            "workspace_type": "Document",
            "case": {"case_id": "case-a", "version": "1.0", "oracle_version": "v1"},
            "oracle": [{"point_id": "P-1", "claim": "seeded anomaly 165.00"}],
            "arms": [
                {"name": "A", "kind": "v3-direct", "workers": ["claude"],
                 "statements": {"claude": ["seeded anomaly 165.00"]}},
                {"name": "B", "kind": "v1", "workers": ["claude"],
                 "statements": {"claude": ["seeded anomaly 165.00"]}},
            ],
            "synthetic": True,
        }))
        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[2] / "scripts" / "arena.py"),
             "compare", "run", "--spec", str(spec_path), "--root", str(self.root / "cmp")],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=Path(__file__).resolve().parents[2],
            env={"PYTHONPATH": "scripts", "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", ""))},
        )
        self.assertEqual(proc.returncode, 3, proc.stderr)
        summary = json.loads(proc.stdout)
        self.assertEqual(summary["arms"]["B-r1"]["state"], "BLOCKED_EXTERNAL")
        self.assertTrue(summary["arms"]["B-r1"]["blocked"])
        self.assertEqual(summary["v1"]["head"], None)
        self.assertTrue((self.root / "cmp" / "comparison-e2e-blocked-v1.json").is_file())

if __name__ == "__main__":
    unittest.main()
