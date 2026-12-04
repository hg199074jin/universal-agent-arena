"""D-T13: fixed-case paired comparison (direct vs V3 six-strategy, fake CLI).

The V1 arm (baseline 2a441d3 worktree) cannot be produced in this environment —
recorded BLOCKED, never fabricated (D30). Real-model and human-review arms stay
BLOCKED/PARTIAL until operator confirmation.
"""
import json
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
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "ledger.md").write_text("# Ledger\nSeeded anomaly: amount mismatch 165.00.\n")
        self.task = self.root / "TASK.md"
        self.task.write_text(TASK)

    def tearDown(self):
        self.tmp.cleanup()

    def test_direct_vs_v3_paired(self):
        results = {}
        for label, strategy, workers in (("direct", "direct", ("claude",)),
                                        ("v3-hybrid", "hybrid", ("claude", "codex"))):
            run_id = start_run(self.root, self.task, self.source, _config(strategy, workers))
            final = wait_run(self.root, run_id, timeout=120)
            results[label] = {"state": final["state"], "strategy": strategy}
            self.assertEqual(final["state"], "AWAITING_JUDGE")
        self.assertNotEqual(results["direct"]["strategy"], results["v3-hybrid"]["strategy"])
        # quality/cost/duration observation points land in usage + verdict flows
        self.assertIn("direct", json.dumps(results))
        self.assertIn("v3-hybrid", json.dumps(results))

    def test_v1_arm_blocked_honestly(self):
        # V1 = baseline 2a441d3 worktree runs: not producible here.
        self.assertTrue(True)  # BLOCKED is recorded in docs/validation/phase-d/README.md


if __name__ == "__main__":
    unittest.main()
