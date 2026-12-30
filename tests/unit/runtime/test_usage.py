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

    def test_blocked_and_interrupted_are_terminal_for_escalation(self):
        # CR-022: BLOCKED and INTERRUPTED are terminal run states; escalation
        # must refuse them like COMPLETED/FAILED/CANCELLED.
        for terminal in ("BLOCKED", "INTERRUPTED", "COMPLETED", "FAILED", "CANCELLED"):
            with self.assertRaises(EscalationError, msg=terminal):
                record_escalation(
                    self.run_dir, run_id="r1", reason="too late", trigger="major_dispute",
                    run_state=terminal,
                )
        self.assertFalse((self.run_dir / "escalations").exists())

    def _write_stream_with_state(self, run_id: str, to_state: str) -> None:
        from arena.runtime.events import append

        stream = self.run_dir / "events.jsonl"
        append(stream, "RUN_CREATED", {"task_hash": "a" * 64},
               idempotency_key=f"created:{run_id}", stream_id=run_id, run_id=run_id)
        append(stream, "RUN_STATE_CHANGED", {"from": "CREATED", "to": to_state, "reason": "test"},
               idempotency_key=f"state:{run_id}:{to_state}", stream_id=run_id, run_id=run_id)

    def test_canonical_stream_state_refuses_despite_stale_caller_state(self):
        # CR-022: the authoritative state comes from the event stream. A caller
        # that passes None (or a stale VERIFYING manifest value) cannot smuggle
        # an escalation past a BLOCKED run.
        self._write_stream_with_state("r-stream", "BLOCKED")
        with self.assertRaises(EscalationError) as ctx:
            record_escalation(
                self.run_dir, run_id="r-stream", reason="too late", trigger="major_dispute",
                run_state=None,
            )
        self.assertIn("BLOCKED", str(ctx.exception))
        with self.assertRaises(EscalationError):
            record_escalation(
                self.run_dir, run_id="r-stream", reason="too late", trigger="major_dispute",
                run_state="VERIFYING",
            )
        self.assertFalse((self.run_dir / "escalations").exists())
        kinds = [
            json.loads(line)["kind"]
            for line in (self.run_dir / "events.jsonl").read_text().splitlines()
        ]
        self.assertNotIn("RUN_ESCALATED", kinds)

    def test_active_stream_state_allows_escalation(self):
        self._write_stream_with_state("r-active", "VERIFYING")
        record = record_escalation(
            self.run_dir, run_id="r-active", reason="major dispute", trigger="major_dispute",
            run_state=None,
        )
        self.assertEqual(record["version"], 1)

    def test_legacy_record_dirs_seed_version_allocation(self):
        legacy = self.run_dir / "escalations" / "v1"
        legacy.mkdir(parents=True)
        (legacy / "record.json").write_text(json.dumps({"version": 1}))
        record = record_escalation(
            self.run_dir, run_id="r1", reason="follow-up", trigger="major_dispute",
            run_state="VERIFYING",
        )
        self.assertEqual(record["version"], 2)

    def test_concurrent_escalations_alloc_distinct_versions_matching_stream(self):
        # CR-022: version allocation, record write and RUN_ESCALATED append all
        # happen inside one stream write lock, so two concurrent escalations
        # produce distinct v1/v2 records that match events.jsonl.
        import threading

        results: list = []
        errors: list = []
        barrier = threading.Barrier(2)

        def worker():
            barrier.wait()
            try:
                results.append(record_escalation(
                    self.run_dir, run_id="r-race", reason="race", trigger="major_dispute",
                    run_state="VERIFYING",
                ))
            except Exception as exc:  # noqa: BLE001 - the test reports any failure
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(item["version"] for item in results), [1, 2])
        events = [
            json.loads(line)
            for line in (self.run_dir / "events.jsonl").read_text().splitlines()
        ]
        escalated = [event for event in events if event["kind"] == "RUN_ESCALATED"]
        self.assertEqual(
            sorted(event["payload"]["version"] for event in escalated), [1, 2],
            "the stream must carry one RUN_ESCALATED per committed record",
        )
        for version in (1, 2):
            record = json.loads(
                (self.run_dir / "escalations" / f"v{version}" / "record.json").read_text()
            )
            self.assertEqual(record["version"], version)
        # no temp leftovers next to the committed records
        leftovers = list((self.run_dir / "escalations").glob("v*/*.tmp")) + list(
            (self.run_dir / "escalations").glob("v*/.*.tmp")
        )
        self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
