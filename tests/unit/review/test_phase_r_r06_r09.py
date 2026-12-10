"""Phase R / R06 + R08 + R09: review evidence refs, frozen budgets, arbitration,
shared budget ledger. Each assertion fails when its production logic is reverted.
"""
import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path

from arena.review.budget import BudgetError, BudgetLedger
from arena.review.evidence import run_evidence_judge, run_review


class R06ReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name) / "run"
        (self.run_dir / "workers" / "claude").mkdir(parents=True)
        (self.run_dir / "evidence").mkdir(parents=True)
        (self.run_dir / "evidence" / "anchors.json").write_text(
            json.dumps({"A1": {"file_id": "f1"}, "A2": {"file_id": "f2"}})
        )
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document", "config": {},
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def test_nested_findings_evidence_refs_are_checked(self):
        # R06: findings[].evidence_refs must be verified — checking only the
        # top-level list silently drops finding-level evidence.
        (self.run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
            "summary": "ok",
            "evidence_refs": [],
            "findings": [
                {"finding_id": "F-1", "statement": "dup",
                 "evidence_refs": [{"anchor_id": "A1"}]},
            ],
        }))
        report = run_evidence_judge(self.run_dir, max_ref_checks=8)
        self.assertEqual(report["referenced_anchors"], 1)
        self.assertIn("A1", report["resolved"])

    def test_review_budgets_come_from_frozen_run_config(self):
        # R06 (reviewer I4): the frozen config review budget must DRIVE the
        # judges. Two anchors + max_ref_checks=1 => the evidence judge stops at
        # 1 local check and reports incomplete. With the default budget it
        # would resolve both.
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document",
            "config": {"review": {"max_judge_requests": 32, "max_ref_checks": 1}},
        }))
        (self.run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
            "summary": "ok",
            "findings": [
                {"finding_id": "F-1", "evidence_refs": [{"anchor_id": "A1"}]},
                {"finding_id": "F-2", "evidence_refs": [{"anchor_id": "A2"}]},
            ],
        }))
        report = run_review(self.run_dir, Path(self.tmp.name), strategy="review")
        self.assertEqual(report["evidence_domain"]["tool_rounds"], 1)
        self.assertTrue(report["evidence_domain"]["incomplete"])
        self.assertFalse(report["completed"])

    def test_default_budgets_when_config_absent(self):
        # Positive control: without a frozen config budget the defaults apply
        # (both anchors resolved, complete) — proves the test above is driven
        # by the frozen config, not a constant.
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document", "config": {},
        }))
        (self.run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
            "summary": "ok",
            "findings": [
                {"finding_id": "F-1", "evidence_refs": [{"anchor_id": "A1"}]},
                {"finding_id": "F-2", "evidence_refs": [{"anchor_id": "A2"}]},
            ],
        }))
        report = run_review(self.run_dir, Path(self.tmp.name), strategy="review")
        self.assertEqual(report["evidence_domain"]["tool_rounds"], 2)
        self.assertFalse(report["evidence_domain"]["incomplete"])

    def test_partial_config_budget_merges_defaults(self):
        # A partial frozen budget dict must not KeyError (defaults merge).
        (self.run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "r", "workspace_type": "Document",
            "config": {"review": {"max_tool_rounds": 2}},
        }))
        (self.run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
            "summary": "ok", "findings": [],
        }))
        report = run_review(self.run_dir, Path(self.tmp.name), strategy="review")
        self.assertIn("rule", report)


class R08ArbitrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_invalid_verdict_and_missing_reason_refused(self):
        from arena.review.arbitration import arbitrate

        with self.assertRaises(ValueError):
            arbitrate(self.run_dir, dispute_id="d1", version=1,
                      resolution="adjudicated", reason="no")
        with self.assertRaises(ValueError):
            arbitrate(self.run_dir, dispute_id="d1", version=1,
                      resolution="accepted", reason="")
        with self.assertRaises(ValueError):
            arbitrate(self.run_dir, dispute_id="d1", version=1,
                      resolution="accepted", reason="   ")
        # Nothing was written for the refused verdicts.
        self.assertFalse((self.run_dir / "review" / "arbitration" / "d1-v1.json").exists())

    def test_version_artifact_is_immutable(self):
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
        on_disk = json.loads(path.read_text())
        self.assertEqual(on_disk["resolution"], "accepted")
        self.assertEqual(on_disk["arbitration_hash"], first["arbitration_hash"])

    def test_hash_binds_verdict_and_reason(self):
        from arena.review.arbitration import arbitrate

        first = arbitrate(self.run_dir, dispute_id="d1", version=1,
                          resolution="accepted", reason="r1")
        second_dir = Path(self.tmp.name) / "run2"
        second_dir.mkdir()
        second = arbitrate(second_dir, dispute_id="d1", version=1,
                           resolution="rejected", reason="r1")
        third_dir = Path(self.tmp.name) / "run3"
        third_dir.mkdir()
        third = arbitrate(third_dir, dispute_id="d1", version=1,
                          resolution="accepted", reason="a different reason")
        self.assertNotEqual(first["arbitration_hash"], second["arbitration_hash"])
        self.assertNotEqual(first["arbitration_hash"], third["arbitration_hash"],)
        self.assertNotEqual(
            first["arbitration_hash"],
            hashlib.sha256(
                json.dumps({"dispute_id": "d1", "version": 1}, sort_keys=True).encode()
            ).hexdigest()[:32],
        )


class R09BudgetTests(unittest.TestCase):
    def test_concurrent_last_quota_race_has_one_winner(self):
        # R09: four threads racing for the LAST slot — exactly one wins.
        ledger = BudgetLedger(planned_logical_calls=2, hard_cap=2)
        ledger.record(logical_stage_calls=1)
        outcomes = []
        barrier = threading.Barrier(4)

        def charge():
            barrier.wait()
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
        self.assertEqual(outcomes.count("won"), 1, outcomes)
        self.assertEqual(ledger.metrics["logical_stage_calls"], 2)

    def test_shared_ledger_charges_are_visible_cross_process(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "ledger.json"
            first = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            first.record(logical_stage_calls=5)
            second = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            self.assertEqual(second.metrics["logical_stage_calls"], 5)
            with self.assertRaises(BudgetError):
                second.record(logical_stage_calls=8)

    def test_partial_mutation_on_error_leaves_ledger_clean(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "l.json"
            ledger = BudgetLedger(planned_logical_calls=4, hard_cap=4, ledger_path=path)
            # (a) unknown metric: nothing may be charged
            with self.assertRaises(BudgetError):
                ledger.record(api_requests=1, bogus_metric=5)
            self.assertEqual(ledger.metrics["api_requests"], 0)
            # (b) cap overflow on the SECOND metric: the FIRST must not be charged
            ledger.metrics["api_requests"] = 4
            with self.assertRaises(BudgetError):
                ledger.record(tokens=1, api_requests=1)  # api_requests would exceed cap
            self.assertEqual(ledger.metrics["tokens"], 0)
            self.assertEqual(ledger.metrics["api_requests"], 4)

    def test_wall_clock_is_shared_and_not_reset(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "l.json"
            first = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            first.record(tokens=1)  # persists wall_started_at
            started = json.loads(path.read_text())["wall_started_at"]
            second = BudgetLedger(planned_logical_calls=11, hard_cap=12, ledger_path=path)
            self.assertEqual(second._started_at, started)
            second.record(tokens=1)
            self.assertEqual(json.loads(path.read_text())["wall_started_at"], started)

    def test_wall_reached_accepts_integer_timestamps(self):
        import time

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "l.json"
            # A JSON integer epoch (seconds) must be honored, not ignored.
            path.write_text(json.dumps({
                "logical_stage_calls": 0, "api_requests": 0, "cli_invocations": 0,
                "turns": 0, "tokens": 0, "reached": [],
                "wall_started_at": int(time.time()) - 100,
            }))
            ledger = BudgetLedger(
                planned_logical_calls=11, hard_cap=12,
                wall_clock_seconds=10, ledger_path=path,
            )
            self.assertTrue(ledger.wall_reached())


if __name__ == "__main__":
    unittest.main()
