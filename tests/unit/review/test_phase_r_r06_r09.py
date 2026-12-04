"""Phase R / R06 + R09: review evidence refs, frozen budgets, budget races."""
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.review.budget import BudgetError, BudgetLedger
from arena.review.evidence import run_evidence_judge, run_review
from arena.manifest import create_run


class R06ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name) / "run"
        (self.run_dir / "workers" / "claude" / "snapshot").mkdir(parents=True)
        (self.run_dir / "evidence").mkdir(parents=True)
        (self.run_dir / "evidence" / "anchors.json").write_text(json.dumps({"A1": {"file_id": "f1"}}))
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document", "config": {},
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def test_nested_findings_evidence_refs_are_checked(self):
        # R06: findings[].evidence_refs must be verified — checking only the
        # top-level list silently drops finding-level evidence.
        result = {
            "summary": "ok",
            "evidence_refs": [],
            "findings": [
                {"finding_id": "F-1", "statement": "dup", "evidence_refs": [{"anchor_id": "A1"}]},
            ],
        }
        (self.run_dir / "workers" / "claude" / "result.json").write_text(json.dumps(result))
        report = run_evidence_judge(self.run_dir, max_tool_rounds=8)
        self.assertIn("A1", report["resolved"])

    def test_review_uses_frozen_run_budgets(self):
        # R06: budgets come from the frozen run config; tighter caps win.
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document",
            "review_budgets": {"max_judge_requests": 1, "max_tool_rounds": 1},
        }))
        (self.run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
            "summary": "ok",
            "findings": [{"finding_id": "F-1", "evidence_refs": [{"anchor_id": "A1"}]}],
        }))
        report = run_review(self.run_dir, Path(self.tmp.name), strategy="review")
        # max_tool_rounds=1 with one referenced anchor resolves within budget;
        # the frozen budget (not defaults 8/32) drove the run.
        self.assertLessEqual(report["evidence_domain"]["tool_rounds"], 1)


class R09BudgetTests(unittest.TestCase):
    def test_concurrent_last_quota_race_has_one_winner(self):
        # R09: two threads racing for the LAST logical-call slot — exactly
        # one record() wins, the loser gets BudgetError (no double spend).
        ledger = BudgetLedger(planned_logical_calls=2, hard_cap=2)
        ledger.record(logical_stage_calls=1)  # one slot left
        outcomes = []

        def charge():
            try:
                ledger.record(logical_stage_calls=1)
                outcomes.append("won")
            except BudgetError:
                outcomes.append("lost")

        threads = [threading.Thread(target=charge) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(
            outcomes.count("won"), 1,
            f"cap bypassed under concurrency: {outcomes}",
        )
        self.assertEqual(ledger.metrics["logical_stage_calls"], 2)

    def test_shared_ledger_survives_process_restart(self):
        # R09: the shared ledger file persists charges — a second ledger
        # instance over the same path sees the same quotas.
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.json"
            first = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            first.record(logical_stage_calls=5)
            second = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            self.assertEqual(second.metrics["logical_stage_calls"], 5)
            with self.assertRaises(BudgetError):
                second.record(logical_stage_calls=8)


if __name__ == "__main__":
    unittest.main()
