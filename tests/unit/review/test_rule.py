"""BA03: Rule Judge scores are computed facts from frozen evidence; veto binds."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.rule import run_rule_judge
from arena.review.rubric import build_rubric


class RuleJudgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        self.evidence = self.run_dir / "evidence"
        self.evidence.mkdir()
        self.summary = {
            "input_snapshot_id": "snap",
            "files": [
                {"file_id": "F1", "parse_status": "parsed"},
                {"file_id": "F2", "parse_status": "parsed"},
                {"file_id": "F3", "parse_status": "unsupported"},
            ],
            "checks": [
                {"status": "verified", "reason": None},
                {"status": "rejected", "reason": "integrity failure in source hash"},
            ],
        }
        (self.evidence / "manifest-summary.json").write_text(json.dumps(self.summary))
        (self.evidence / "anchors.json").write_text(json.dumps({"A1": {"anchor_id": "A1"}, "A2": {"anchor_id": "A2"}}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_scores_are_deterministic_and_weighted(self):
        report = run_rule_judge(self.run_dir, build_rubric("Document"), max_judge_requests=16)
        self.assertEqual(report["judge"], "rule")
        expected = sum(
            report["scores"][dimension["id"]] * float(dimension["weight"])
            for dimension in build_rubric("Document")["dimensions"]
        ) / 100.0
        self.assertAlmostEqual(report["weighted_total"], expected, places=2)
        self.assertEqual(set(report["scores"]), {"accuracy", "completeness", "evidence", "safety", "clarity"})
        self.assertEqual(report["incomplete"], False)
        self.assertEqual(report["deterministic_failure"], True)  # rejected integrity check -> veto

    def test_review_budget_exceeded_is_incomplete(self):
        report = run_rule_judge(self.run_dir, build_rubric("Document"), max_judge_requests=1)
        self.assertTrue(report["incomplete"])

    def test_no_veto_without_rejected_checks(self):
        self.summary["checks"] = [{"status": "verified", "reason": None}]
        (self.evidence / "manifest-summary.json").write_text(json.dumps(self.summary))
        report = run_rule_judge(self.run_dir, build_rubric("Document"), max_judge_requests=16)
        self.assertFalse(report["deterministic_failure"])


if __name__ == "__main__":
    unittest.main()
