"""C04/C-T12: six strategies end-to-end through the SAME core runner
(fake CLI workers), plus a business-class synthetic task compared across
the fixed four-worker baseline. Matrix legal/illegal states are covered
in tests/unit/strategy/test_planner.py; here each strategy runs for real.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import start_run, wait_run
from arena.strategy.taskpacks import PackInjectionError, pack_worker_view

FAKE_AGENT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"

TASK = "# Task\nIdentify the seeded anomaly in the ledger fixture.\n"


def _config(strategy, workers=("claude",)):
    config = default_config()
    config.strategy = strategy
    config.agents = {
        name: AgentConfig(command=str(FAKE_AGENT), enabled=True) for name in workers
    }
    return config


class SixStrategyE2ETests(unittest.TestCase):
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

    def _run(self, strategy, workers):
        run_id = start_run(self.root, self.task, self.source, _config(strategy, workers))
        final = wait_run(self.root, run_id, timeout=60)
        return run_id, final

    def test_race_strategy_runs_and_freezes(self):
        run_id, final = self._run("race", ("claude", "codex"))
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["strategy"], "race")
        self.assertIsNotNone(manifest["execution_plan"])

    def test_direct_strategy_runs_single_worker(self):
        run_id, final = self._run("direct", ("claude",))
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["strategy"], "direct")

    def test_review_strategy_runs_one_plus_one(self):
        run_id, final = self._run("review", ("claude", "codex"))
        self.assertEqual(final["state"], "AWAITING_JUDGE")

    def test_debate_requires_deep(self):
        config = _config("debate", ("claude", "codex"))
        config.review_depth = "Standard"
        with self.assertRaises(Exception):
            start_run(self.root, self.task, self.source, config)

    def test_hybrid_deep_is_rejected_at_preflight(self):
        # RC09: Team/Hybrid Deep has no executable review plan, so it is
        # refused explicitly (never silently downgraded to Standard).
        from arena.config import ConfigError

        config = _config("hybrid", ("claude", "codex"))
        config.review_depth = "Deep"
        with self.assertRaises(ConfigError):
            start_run(self.root, self.task, self.source, config)
        self.assertEqual(list((self.root / "runs").glob("*")) if (self.root / "runs").exists() else [], [])

    def test_hybrid_standard_runs_with_same_baseline(self):
        config = _config("hybrid", ("claude", "codex"))
        run_id = start_run(self.root, self.task, self.source, config)
        final = wait_run(self.root, run_id, timeout=60)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        quorum = manifest.get("quorum") or {}
        self.assertTrue(quorum.get("ranking_allowed"))

    def test_debate_accepts_deep_and_freezes(self):
        # debate reuses the Deep chain; two workers cross-examine, then the
        # run reaches the judge (positive Deep debate E2E).
        config = _config("debate", ("claude", "codex"))
        config.review_depth = "Deep"
        run_id = start_run(self.root, self.task, self.source, config)
        final = wait_run(self.root, run_id, timeout=120)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["strategy"], "debate")

    def test_team_deep_is_rejected_at_preflight(self):
        from arena.config import ConfigError

        config = _config("team", ("claude",))
        config.review_depth = "Deep"
        with self.assertRaises(ConfigError):
            start_run(self.root, self.task, self.source, config)

    def test_team_standard_waits_for_integration(self):
        # team runs stop at the operator integration gate: heterogeneous
        # subtasks are never auto-judged (C-T06).
        config = _config("team", ("claude",))
        run_id = start_run(self.root, self.task, self.source, config)
        final = wait_run(self.root, run_id, timeout=60)
        self.assertEqual(final["state"], "AWAITING_INTEGRATION")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["strategy"], "team")

    def test_business_class_pack_runs_four_worker_race(self):
        """C-T12: business-class synthetic task vs the fixed four-worker baseline."""
        baseline = ("claude", "codex", "agy", "opencode")
        run_id, final = self._run("race", baseline)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(sorted(manifest["workers"]), sorted(baseline))
        # plan hash identical for the same content at a different path
        from arena.strategy.planner import build_execution_plan
        from arena.workspaces import content_input_hash

        other = self.root / "copy"
        other.mkdir()
        (other / "ledger.md").write_text((self.source / "ledger.md").read_text())
        plan_a = build_execution_plan(
            task_text=TASK, input_hash=content_input_hash(self.source),
            workspace_type="Document", race_type=None, review_depth="Standard",
            strategy="race", permissions={}, limits={}, risk=None,
        )
        plan_b = build_execution_plan(
            task_text=TASK, input_hash=content_input_hash(other),
            workspace_type="Document", race_type=None, review_depth="Standard",
            strategy="race", permissions={}, limits={}, risk=None,
        )
        self.assertEqual(plan_a["plan_hash"], plan_b["plan_hash"])


class OracleIsolationTests(unittest.TestCase):
    def test_worker_view_never_contains_oracle(self):
        view = pack_worker_view(Path(__file__).resolve().parents[2] / "packs" / "doc-issue-identification" / "1.0.0")
        self.assertNotIn("oracle", json.dumps(view))
        for value in view.values():
            if isinstance(value, str):
                self.assertNotIn("Sealed oracle", value)


if __name__ == "__main__":
    unittest.main()
