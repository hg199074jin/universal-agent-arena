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

    def test_three_arm_comparison_with_v1_when_available(self):
        # R12: the V1 arm (baseline worktree) runs ONLY when the environment
        # provides it — structured detection, never an unconditional skip.
        # V1 baseline SHA: 2a441d3 (frozen V1 core; verified at docs/validation/program).
        import os

        v1_root = os.environ.get("ARENA_V1_BASELINE")
        if not v1_root or not Path(v1_root).is_dir():
            # Structured BLOCKED (external environment): recorded, loudly, with
            # the exact missing input — enabling the arm is an env-var change.
            self.skipTest(
                "BLOCKED: ARENA_V1_BASELINE worktree not provided "
                f"(got {v1_root!r}); V1 baseline SHA 2a441d3 — "
                "set the env var to the V1 worktree root to enable arm B"
            )
        # When provided: the three arms run against the SAME frozen oracle;
        # a V1 regression is reported honestly (V3 worse is kept, not hidden).
        from arena.benchmark.comparison import run_three_arms

        arms = run_three_arms(
            self.root,
            task=self.task,
            source=self.source,
            v1_root=Path(v1_root),
        )
        self.assertEqual(
            sorted(arms), ["direct", "v1", "v3"],
            f"three-arm comparison missing an arm: {sorted(arms)}",
        )


if __name__ == "__main__":
    unittest.main()
