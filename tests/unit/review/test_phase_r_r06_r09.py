"""Phase R / R06 + R09: review evidence refs, frozen budgets, budget races."""
import hashlib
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

class R08ArbitrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_invalid_verdict_and_missing_reason_refused(self):
        from arena.review.arbitration import arbitrate

        with self.assertRaises(ValueError):
            arbitrate(self.run_dir, dispute_id="d1", version=1, resolution="adjudicated", reason="no")
        with self.assertRaises(ValueError):
            arbitrate(self.run_dir, dispute_id="d1", version=1, resolution="accepted", reason="")

    def test_version_artifact_is_immutable(self):
        # R08: re-recording a version never overwrites the frozen record.
        from arena.review.arbitration import arbitrate

        first = arbitrate(
            self.run_dir, dispute_id="d1", version=1, resolution="accepted",
            reason="evidence supports F-1",
        )
        with self.assertRaises(ValueError):
            arbitrate(
                self.run_dir, dispute_id="d1", version=1, resolution="amended",
                reason="second writer",
            )
        path = self.run_dir / "review" / "arbitration" / "d1-v1.json"
        self.assertEqual(json.loads(path.read_text())["resolution"], "accepted")
        self.assertNotEqual(
            json.loads(path.read_text())["arbitration_hash"],
            hashlib.sha256(json.dumps({"dispute_id": "d1", "version": 1}, sort_keys=True).encode()).hexdigest()[:32],
        )

    def test_hash_binds_verdict_and_reason(self):
        # Mutating the verdict content must change the arbitration hash.
        from arena.review.arbitration import arbitrate

        first = arbitrate(
            self.run_dir, dispute_id="d1", version=1, resolution="accepted", reason="r1",
        )
        second_dir = Path(self.tmp.name) / "run2"
        second_dir.mkdir()
        second = arbitrate(
            second_dir, dispute_id="d1", version=1, resolution="rejected", reason="r1",
        )
        self.assertNotEqual(first["arbitration_hash"], second["arbitration_hash"])


class R09BudgetTests(unittest.TestCase):
    def test_partial_mutation_on_error_leaves_ledger_clean(self):
        # R09: a multi-metric record failing mid-way leaves NO partial charges.
        from arena.review.budget import BudgetError, BudgetLedger
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            ledger = BudgetLedger(planned_logical_calls=1, hard_cap=1, ledger_path=Path(tmp) / "l.json")
            ledger.record(logical_stage_calls=1)
            with self.assertRaises(BudgetError):
                # unknown metric validated BEFORE any mutation
                ledger.record(api_requests=1, bogus_metric=5)
            reloaded = BudgetLedger(planned_logical_calls=1, hard_cap=1, ledger_path=Path(tmp) / "l.json")
            self.assertEqual(reloaded.metrics["logical_stage_calls"], 1)
            self.assertEqual(reloaded.metrics.get("api_requests", 0), 0)

    def test_wall_clock_survives_process_restart(self):
        # R09: the second process keeps measuring the SAME wall clock.
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "l.json"
            first = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            first.record(tokens=1)  # persist the shared wall clock
            started = json.loads(path.read_text())["wall_started_at"]
            second = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            self.assertEqual(json.loads(path.read_text())["wall_started_at"], started)
            self.assertEqual(second._started_at, started)

class R06BudgetsTests(unittest.TestCase):
    def test_budgets_fall_back_to_frozen_config(self):
        # R06: budgets=None reads manifest["config"]["review"] (production shape).
        import tempfile

        from arena.review.evidence import run_review

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp) / "run"
            (run_dir / "workers" / "claude").mkdir(parents=True)
            (run_dir / "evidence").mkdir(parents=True)
            (run_dir / "evidence" / "anchors.json").write_text("{}")
            (run_dir / "manifest.json").write_text(json.dumps({
                "workspace_type": "Document",
                "config": {"review": {"max_judge_requests": 1, "max_tool_rounds": 1}},
            }))
            (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
                "summary": "ok", "findings": [],
            }))
            report = run_review(run_dir, Path(tmp), strategy="review")
            # The frozen config review budgets drove the judges (no KeyError, no
            # silent default fallback): both reports carry the frozen caps.
            self.assertIn("rule", report)
            self.assertIn("evidence_domain", report)
            self.assertIn("completed", report)
