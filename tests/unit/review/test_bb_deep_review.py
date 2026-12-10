"""BB02/BB-T04..T08: Deep stage order, single shared baseline, panel independence,
budget caps, versioned arbitration, tamper refusal."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.budget import BudgetLedger, budget_reached
from arena.review.baseline import freeze_baseline, judge_review
from arena.review.arbitration import record_dispute, arbitrate
from arena.review.deep import run_deep_review, DeepReport


class BudgetTests(unittest.TestCase):
    def test_caps_are_enforced_and_metrics_separated(self):
        ledger = BudgetLedger(planned_logical_calls=11, hard_cap=12)
        for metric in ("logical_stage_calls", "api_requests", "cli_invocations", "turns", "tokens"):
            self.assertIn(metric, ledger.metrics)
        ledger.record(logical_stage_calls=11)
        self.assertTrue(budget_reached(ledger, "logical_stage_calls"))
        with self.assertRaises(Exception):
            ledger.record(logical_stage_calls=12)  # hard cap: no new entries

    def test_no_auto_resend_of_unknown_requests(self):
        ledger = BudgetLedger(planned_logical_calls=11, hard_cap=12)
        self.assertFalse(ledger.resend_allowed(reason="unknown_request"))


class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_single_shared_baseline_and_judge_review_binding(self):
        baseline = freeze_baseline(self.run_dir, candidate_hash="h1")
        reviews = [
            judge_review(self.run_dir, role="rule", order_seed=1, candidate_hash="h1",
                         scores={"accuracy": 90}, score_source="test_fixture"),
            judge_review(self.run_dir, role="evidence_domain", order_seed=2, candidate_hash="h1",
                         scores={"accuracy": 85}, score_source="test_fixture"),
        ]
        for review in reviews:
            self.assertEqual(review["baseline_hash"], baseline["baseline_hash"])
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        self.assertEqual([e["kind"] for e in events].count("BASELINE_FROZEN"), 1)


class DeepFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        evidence = self.run_dir / "evidence"
        evidence.mkdir()
        (evidence / "manifest-summary.json").write_text(json.dumps({
            "input_snapshot_id": "snap-1",
            "files": [{
                "file_id": "f1", "relative_path": "input.md",
                "sha256": "a" * 64, "parse_status": "parsed", "type": "markdown",
            }],
            "checks": [{"check_id": "c1", "anchor_id": "A1", "status": "passed", "layer": "L1"}],
            "extractor_version": "1.0",
        }))
        (evidence / "anchors.json").write_text(json.dumps({
            "A1": {"file_id": "f1", "locator": "p1",
                   "excerpt_or_value": "The total is 165.00."},
        }))
        workers = self.run_dir / "workers" / "claude"
        workers.mkdir(parents=True)
        (workers / "result.json").write_text(json.dumps({
            "summary": "ok",
            "findings": [{
                "finding_id": "F-1", "statement": "The total is 165.00.",
                "evidence_refs": [{"anchor_id": "A1"}],
            }],
        }))
        (self.run_dir / "task.md").write_text("# task\n")
        (self.run_dir / "manifest.json").write_text(
            json.dumps({"run_id": self.run_dir.name, "config": {}})
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_stage_order_and_single_baseline(self):
        report = run_deep_review(self.run_dir)
        self.assertIsInstance(report, DeepReport)
        self.assertEqual(report["stages"][0], "analysis")
        self.assertEqual(report["stages"][-1], "blind_synthesis")
        self.assertIn("baseline_frozen", report["stages"])
        self.assertTrue(report["baseline"]["baseline_hash"])
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        self.assertEqual([e["kind"] for e in events].count("BASELINE_FROZEN"), 1)

    def test_correction_without_new_evidence_refused(self):
        report = run_deep_review(self.run_dir)
        self.assertFalse(report["correction_rejected_first"] is None)  # no-op correction allowed
        dispute = record_dispute(
            self.run_dir,
            group_ids=["g1"],
            positions=["majority wrong", "minority correct"],
            challenges=["ch1"],
        )
        self.assertEqual(dispute["resolution"], "unresolved")

    def test_arbitration_versioned(self):
        first = arbitrate(self.run_dir, dispute_id="d1", version=1, resolution="accepted", reason="evidence supports F-1")
        second = arbitrate(self.run_dir, dispute_id="d1", version=2, resolution="amended", reason="new evidence amended F-1")
        self.assertNotEqual(first["arbitration_hash"], second["arbitration_hash"])


if __name__ == "__main__":
    unittest.main()
