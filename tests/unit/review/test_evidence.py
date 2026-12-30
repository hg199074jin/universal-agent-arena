"""BA03/F-R01: deterministic evidence resolution, labelled as deterministic.

F-R01 splits the old "Evidence/Domain judge" into two things: a deterministic
resolver (this module's ``run_evidence_judge``) and the real intelligent
Evidence/Domain evaluator that ``run_review`` drives. The deterministic part
must never be reported under the intelligent role's name.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.evidence import review_required, run_evidence_judge


class EvidenceJudgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        self.evidence = self.run_dir / "evidence"
        self.evidence.mkdir()
        (self.evidence / "anchors.json").write_text(
            json.dumps({
                "A1": {"anchor_id": "A1", "content_hash": "h1",
                       "locator_payload": {"path": "ledger.csv", "row_id": "r1"},
                       "excerpt_or_value": "P001,C01,INV001,5000.00"},
            })
        )
        self.workers = self.run_dir / "workers"
        self.workers.mkdir()
        result = self.workers / "claude" / "result.json"
        result.parent.mkdir()
        result.write_text(
            json.dumps(
                {"evidence_refs": [{"anchor_id": "A1"}, "anchor:A9", {"relative_path": "legacy.csv", "locator": "L1"}]}
            )
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_review_required_only_for_review_strategy(self):
        self.assertTrue(review_required("review"))
        self.assertFalse(review_required("race"))

    def test_resolved_and_unresolved_partition(self):
        report = run_evidence_judge(self.run_dir, max_ref_checks=8)
        self.assertEqual(report["resolved"], ["A1"])
        self.assertEqual(report["unresolved"], ["A9"])
        # F-R01: deterministic resolution is NOT the intelligent role.
        self.assertEqual(report["judge"], "deterministic_evidence")
        self.assertFalse(report["incomplete"])
        # A legacy dict ref with no anchor_id is reported unresolved, never dropped.
        self.assertIn(None, [ref["anchor_id"] for ref in report["claims"][0]["unresolved_refs"]])

    def test_ref_check_budget_is_a_hard_cap(self):
        # RC13: the local reference-check budget is its own knob, not the
        # model tool-round budget.
        report = run_evidence_judge(self.run_dir, max_ref_checks=1)
        self.assertEqual(report["ref_checks"], 1)
        self.assertEqual(report["tool_rounds"], 1)  # compatibility alias
        self.assertTrue(report["incomplete"])


if __name__ == "__main__":
    unittest.main()
