"""Phase R / R04: Deep judge scores must come from a REAL source — never order.

RED first (audit anchor 5232758): run_deep_review fabricated
scores={"accuracy": float(len(report.judges) * 10)} in Stage 8.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.deep import run_deep_review


class R04NoFabricatedScoresTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name)
        evidence = self.run_dir / "evidence"
        evidence.mkdir()
        (evidence / "manifest-summary.json").write_text(json.dumps({"files": [], "checks": []}))
        (evidence / "anchors.json").write_text("{}")
        (self.run_dir / "workers").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_deep_without_real_judge_adapter_is_incomplete(self):
        # Without a real (or explicitly injected test) judge evaluator the
        # Deep chain must stop as INCOMPLETE — never emit fabricated scores.
        report = run_deep_review(self.run_dir)
        self.assertFalse(report.completed, "Deep completed without any real judge source")
        self.assertTrue(report.incomplete)
        self.assertIn("judge", (report.reason or "").lower())
        self.assertEqual(report.judges, [])

    def test_judge_scores_come_from_injected_source_with_provenance(self):
        # A test-only evaluator is explicit: its scores are candidate-content
        # derived, and every judge review carries score_source provenance.
        def fake_judge(*, role, candidate_hash, run_dir, baseline, **kw):
            # V4/S08: a legal score set covers every frozen rubric dimension.
            return {"scores": {"accuracy": 87, "completeness": 80, "evidence": 91,
                               "safety": 90, "clarity": 85},
                    "score_source": "test_fixture",
                    "rationale": f"{role} reviewed {candidate_hash[:8]}"}

        report = run_deep_review(self.run_dir, judge_evaluator=fake_judge)
        self.assertTrue(report.completed)
        self.assertGreaterEqual(len(report.judges), 1)
        for review in report.judges:
            self.assertEqual(review["score_source"], "test_fixture")
            self.assertEqual(review["scores"]["accuracy"], 87)
            self.assertNotIn(review["scores"]["accuracy"], (10, 20, 30, 40, 50))

    def test_scores_are_not_order_derived(self):
        # Two evaluators yielding different content scores must produce
        # different recorded scores (order must not decide the score).
        def low_judge(**kwargs):
            return {"scores": {"accuracy": 42, "completeness": 42, "evidence": 42,
                               "safety": 42, "clarity": 42}, "score_source": "test_fixture"}

        def high_judge(**kwargs):
            return {"scores": {"accuracy": 88, "completeness": 88, "evidence": 88,
                               "safety": 88, "clarity": 88}, "score_source": "test_fixture"}

        with tempfile.TemporaryDirectory() as other:
            other_dir = Path(other)
            (other_dir / "evidence").mkdir()
            (other_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({"files": [], "checks": []}))
            (other_dir / "evidence" / "anchors.json").write_text("{}")
            (other_dir / "workers").mkdir()
            low = run_deep_review(other_dir, judge_evaluator=low_judge)
        high = run_deep_review(self.run_dir, judge_evaluator=high_judge)
        low_scores = {json.dumps(r["scores"], sort_keys=True) for r in low.judges}
        high_scores = {json.dumps(r["scores"], sort_keys=True) for r in high.judges}
        self.assertTrue(low_scores and high_scores)
        self.assertNotEqual(low_scores, high_scores)


if __name__ == "__main__":
    unittest.main()
