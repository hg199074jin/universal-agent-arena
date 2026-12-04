"""Phase R / R10-R12: persistent mappings, unified aggregation, three-arm."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.aggregation import evaluate, load_catalog_facts, trend_buckets
from arena.benchmark.mappings import (
    confirm_mapping,
    list_pending_review,
    propose_mapping,
    reject_mapping,
    supersede_mapping,
)


class R10MappingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _propose(self, **kw):
        payload = dict(
            track_ref="t1", trial="trial-1", run_id="r1",
            candidate="claude", point_id="P-1",
        )
        payload.update(kw)
        return propose_mapping(self.root, **payload)

    def _confirm(self, mapping_id):
        return confirm_mapping(
            self.root, mapping_id=mapping_id, reviewer="a",
            channel="tty", reviewed_hash="h" * 32, reason="ok",
        )

    def test_proposal_never_is_truth(self):
        # R-T31: a proposal is pending — it can never enter truth tables.
        self._propose()
        table = list_pending_review(self.root)
        self.assertEqual(len(table), 1)
        self.assertEqual(table[0]["status"], "proposed")
        evaluation = evaluate(self.root, oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 0)
        self.assertEqual(evaluation["pending"], 1)

    def test_confirmation_requires_human_and_is_idempotent(self):
        mapping = self._propose()
        first = self._confirm(mapping["mapping_id"])
        second = self._confirm(mapping["mapping_id"])
        self.assertEqual(first["status"], "confirmed")
        self.assertEqual(second["mapping_id"], first["mapping_id"])
        evaluation = evaluate(self.root, oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 1)

    def test_tp_never_exceeds_frozen_oracle(self):
        # R-T34: confirmed mappings on points OUTSIDE the frozen oracle set
        # are not TP.
        self._propose()
        self._confirm(list_pending_review(self.root)[0]["mapping_id"])
        self._propose(trial="trial-2", run_id="r2", point_id="P-outside")
        outside = [
            m["mapping_id"] for m in list_pending_review(self.root)
            if m["point_id"] == "P-outside"
        ][0]
        self._confirm(outside)
        evaluation = evaluate(self.root, oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 1)
        self.assertEqual(evaluation["fp"], 1)

    def test_recall_zero_when_complete_eval_misses_all(self):
        # R-T35: complete evaluation, zero hits -> recall 0 (not N/A).
        self._propose(point_id="P-outside")
        self._confirm(list_pending_review(self.root)[0]["mapping_id"])
        evaluation = evaluate(self.root, oracle_points=["P-1", "P-2"])
        self.assertEqual(evaluation["recall"], 0.0)
        self.assertEqual(evaluation["tp"], 0)

    def test_rejection_binds_its_own_point(self):
        mapping = self._propose()
        reject_mapping(self.root, mapping_id=mapping["mapping_id"], reviewer="a", reason="wrong")
        evaluation = evaluate(self.root, oracle_points=["P-1"])
        self.assertEqual(evaluation["fp"], 1)
        self.assertEqual(evaluation["tp"], 0)

    def test_superseded_mapping_never_counts(self):
        mapping = self._propose()
        self._confirm(mapping["mapping_id"])
        supersede_mapping(
            self.root, mapping_id=mapping["mapping_id"], reason="v2",
            reviewer="a", channel="tty",
        )
        evaluation = evaluate(self.root, oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 0)

    def test_two_trials_same_point_stay_separate(self):
        # R-T36: two trials on the same point are two mappings — never merged.
        first = self._propose()
        second = self._propose(trial="trial-2", run_id="r2")
        self.assertNotEqual(first["mapping_id"], second["mapping_id"])
        self.assertEqual(len(list_pending_review(self.root)), 2)


class R11AggregationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_trend_requires_all_dimensions(self):
        # R11: a fact row missing config_fingerprint never lands in a bucket.
        self.assertEqual(trend_buckets([{"state": "COMPLETED"}], []), [])

    def test_oracle_required_for_recall(self):
        # Without the frozen oracle set recall is honestly N/A — never 0.
        evaluation = evaluate(self.root)
        self.assertIsNone(evaluation["recall"])


class R12ThreeArmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_comparison_runs_three_arms_when_v1_missing(self):
        # The harness degrades arm B honestly (BLOCKED_EXTERNAL) while
        # A and C still produce real observations.
        from arena.benchmark.comparison import run_three_arms

        root = Path(self.tmp.name) / "root"
        root.mkdir()
        (root / "task.md").write_text("# Task\nDo X.\n")
        source = root / "source"
        source.mkdir()
        (source / "x.md").write_text("x")
        arms = run_three_arms(
            root, task=root / "task.md", source=source,
            v1_root=Path(self.tmp.name) / "nonexistent",
        )
        self.assertEqual(sorted(arms), ["direct", "v1", "v3"])
        self.assertEqual(arms["v1"]["state"], "BLOCKED_EXTERNAL")
        self.assertIn("state", arms["direct"])
        self.assertIn("state", arms["v3"])

    def test_v1_arm_blocked_without_worktree(self):
        # R-T38: without ARENA_V1_BASELINE the V1 arm is a structured BLOCKED,
        # never a fabricated number — and never an unconditional skip.
        env = dict(os.environ)
        env.pop("ARENA_V1_BASELINE", None)
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "-v",
             "tests.e2e.test_phase_d_acceptance.PhaseDAcceptanceTests."
             "test_three_arm_comparison_with_v1_when_available"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[3],
            env={**env, "PYTHONPATH": "scripts"},
        )
        output = proc.stdout + proc.stderr
        self.assertIn("BLOCKED: ARENA_V1_BASELINE worktree not provided", output)


if __name__ == "__main__":
    unittest.main()
