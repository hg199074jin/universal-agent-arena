"""C02/C-T05..T07: usage ledger honesty, strategy budget delegation, escalation rules."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.runtime.usage import load_usage, record_usage
from arena.strategy.budget import StrategyBudgetError, check_strategy_budget, strategy_ledger
from arena.strategy.escalation import EscalationError, record_escalation
from arena.review.budget import BudgetError, BudgetLedger


class UsageLedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unknown_cost_is_null_and_warned_never_zero(self):
        record = record_usage(
            self.run_dir, run_id="r1", strategy="race", scope="run", attempt_id="a1",
            tokens_actual=None, tokens_estimated=None, cost_actual_usd=None,
        )
        self.assertIsNone(record["cost_actual_usd"])
        self.assertTrue(any("never recorded as 0" in w for w in record["warnings"]))
        self.assertEqual(record["cost_status"], "unknown")

    def test_actual_vs_estimated_are_separate(self):
        record = record_usage(
            self.run_dir, run_id="r1", strategy="review", scope="run", attempt_id="a1",
            tokens_actual=1200, tokens_estimated=900, tokens_status="actual",
            cost_actual_usd=0.02, cost_status="actual", billing_mode="api_metered",
        )
        self.assertEqual(record["tokens_actual"], 1200)
        self.assertEqual(record["tokens_estimated"], 900)
        loaded = load_usage(self.run_dir)
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0]["billing_mode"], "api_metered")
        kinds = [
            json.loads(line)["kind"]
            for line in (self.run_dir / "events.jsonl").read_text().splitlines()
        ]
        self.assertIn("USAGE_RECORDED", kinds)

    def test_subscription_usage_is_not_per_call_billing(self):
        record = record_usage(
            self.run_dir, run_id="r1", strategy="race", scope="run", attempt_id="a1",
            cost_estimate_usd=None, billing_mode="subscription",
        )
        self.assertTrue(any("not per-call billing" in w for w in record["warnings"]))


class StrategyBudgetTests(unittest.TestCase):
    def test_delegates_to_single_ledger_authority(self):
        from arena.config import default_config

        ledger = strategy_ledger("debate", default_config())
        self.assertIsInstance(ledger, BudgetLedger)
        self.assertEqual(ledger.hard_cap, 13)  # 12 planned + 1 headroom
        for _ in range(13):
            ledger.record(logical_stage_calls=1)
        with self.assertRaises(BudgetError):
            ledger.record(logical_stage_calls=1)

    def test_unknown_cost_refused_under_strict_cap(self):
        from arena.config import default_config

        ledger = strategy_ledger("direct", default_config())
        with self.assertRaises(StrategyBudgetError):
            check_strategy_budget(ledger, max_budget_usd=1.0, known_cost_usd=None)

    def test_over_budget_refused(self):
        from arena.config import default_config

        ledger = strategy_ledger("direct", default_config())
        with self.assertRaises(StrategyBudgetError):
            check_strategy_budget(ledger, max_budget_usd=1.0, known_cost_usd=2.0)


class BudgetLedgerAuthority:
    pass


class EscalationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_versioned_records_and_terminal_refusal(self):
        first = record_escalation(
            self.run_dir, run_id="r1", reason="major dispute", trigger="major_dispute",
            run_state="VERIFYING",
        )
        self.assertEqual(first["version"], 1)
        second = record_escalation(
            self.run_dir, run_id="r1", reason="insufficient coverage", trigger="insufficient_coverage",
            run_state="JUDGING",
        )
        self.assertEqual(second["version"], 2)
        with self.assertRaises(EscalationError):
            record_escalation(
                self.run_dir, run_id="r1", reason="too late", trigger="major_dispute",
                run_state="VERDICT_FROZEN",
            )

    def test_escalation_emits_event_chain(self):
        record = record_escalation(
            self.run_dir, run_id="r1", reason="major dispute", trigger="major_dispute",
            run_state="VERIFYING",
        )
        kinds = [
            json.loads(line)["kind"]
            for line in (self.run_dir / "events.jsonl").read_text().splitlines()
        ]
        self.assertIn("RUN_ESCALATED", kinds)

    def test_budget_delta_requires_authorization(self):
        with self.assertRaises(EscalationError):
            record_escalation(
                self.run_dir, run_id="r1", reason="needs more budget", trigger="major_dispute",
                budget_delta={"logical_calls": 4}, run_state="VERIFYING",
            )
        approved = record_escalation(
            self.run_dir, run_id="r1", reason="needs more budget", trigger="major_dispute",
            budget_delta={"logical_calls": 4}, authorization_ref="auth-1", run_state="VERIFYING",
        )
        self.assertEqual(approved["authorization_ref"], "auth-1")


if __name__ == "__main__":
    unittest.main()
