"""Phase R follow-up / S11: durable intent BEFORE the call, one settlement, no resend.

RED (b78a032): the worker spawn recorded EXTERNAL_INTENT *after* launching and
the budget was charged at finalization — a crash could consume quota with no
evidence, and an unknown outcome had no path to stay reserved-and-unsent.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.manifest import create_run
from arena.review.budget import BudgetError, BudgetLedger
from arena.runtime import lifecycle
from arena.runtime.events import replay
from arena.runtime.tickets import (
    TicketError,
    reserve_external_call,
    settle_external_call,
)


class ExternalTicketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.run.run_dir.mkdir(parents=True, exist_ok=True)
        self.ledger = BudgetLedger(
            planned_logical_calls=4, hard_cap=6,
            ledger_path=self.run.run_dir / "budget-ledger.json",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _kinds(self):
        return [record.event["kind"] for record in replay(lifecycle.run_stream(self.run))]

    def _payloads(self, kind):
        return [
            record.event["payload"]
            for record in replay(lifecycle.run_stream(self.run))
            if record.event["kind"] == kind
        ]

    def test_intent_is_durable_before_the_call_and_reserves_budget(self):
        ticket = reserve_external_call(
            self.run, self.ledger, stage="judge", kind="api",
            request={"role": "judge", "prompt": "x"},
        )
        # The intent exists BEFORE any settlement, and the budget is already charged.
        self.assertIn("EXTERNAL_INTENT", self._kinds())
        self.assertEqual(self.ledger.metrics["logical_stage_calls"], 1)
        intent = self._payloads("EXTERNAL_INTENT")[-1]
        for key in ("operation_id", "stage", "kind", "request_sha256", "reserved", "deadline_utc"):
            self.assertIn(key, intent)
        self.assertEqual(intent["operation_id"], ticket.operation_id)
        self.assertEqual(intent["reserved"], {"logical_stage_calls": 1})

    def test_settlement_is_single_and_records_outcome(self):
        ticket = reserve_external_call(
            self.run, self.ledger, stage="judge", kind="api", request={"p": 1}
        )
        settle_external_call(
            self.run, ticket, status="success",
            usage={"prompt_tokens": 10, "completion_tokens": 5},
            observed_model="observed-model-x", response={"content": "ok"},
        )
        results = self._payloads("EXTERNAL_RESULT")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "success")
        self.assertEqual(results[0]["observed_model"], "observed-model-x")
        self.assertEqual(results[0]["usage"]["prompt_tokens"], 10)
        with self.assertRaises(TicketError):
            settle_external_call(self.run, ticket, status="success")

    def test_unknown_outcome_keeps_the_reservation(self):
        ticket = reserve_external_call(
            self.run, self.ledger, stage="judge", kind="api", request={"p": 2}
        )
        settle_external_call(self.run, ticket, status="unknown", error_class="timeout")
        self.assertEqual(self.ledger.metrics["logical_stage_calls"], 1, "unknown must not refund")

    def test_replay_never_reserves_again_and_reports_settled_state(self):
        first = reserve_external_call(
            self.run, self.ledger, stage="judge", kind="api", request={"p": 3},
            operation_id="op-fixed",
        )
        settle_external_call(self.run, first, status="success")
        before = self.ledger.metrics["logical_stage_calls"]
        second = reserve_external_call(
            self.run, self.ledger, stage="judge", kind="api", request={"p": 3},
            operation_id="op-fixed",
        )
        self.assertTrue(second.is_replay)
        self.assertTrue(second.settled)
        self.assertEqual(second.outcome, "success")
        self.assertEqual(self.ledger.metrics["logical_stage_calls"], before,
                         "a replay must not charge again")
        self.assertEqual(len(self._payloads("EXTERNAL_INTENT")), 1)

    def test_same_operation_different_request_is_refused(self):
        reserve_external_call(
            self.run, self.ledger, stage="judge", kind="api", request={"p": 4},
            operation_id="op-x",
        )
        with self.assertRaises(TicketError):
            reserve_external_call(
                self.run, self.ledger, stage="judge", kind="api", request={"p": 999},
                operation_id="op-x",
            )

    def test_budget_exhaustion_prevents_any_intent(self):
        tight = BudgetLedger(planned_logical_calls=1, hard_cap=1,
                             ledger_path=self.run.run_dir / "tight.json")
        reserve_external_call(self.run, tight, stage="a", kind="api", request={"p": 5})
        intents_before = len(self._payloads("EXTERNAL_INTENT"))
        with self.assertRaises(TicketError):
            reserve_external_call(self.run, tight, stage="b", kind="api", request={"p": 6})
        self.assertEqual(len(self._payloads("EXTERNAL_INTENT")), intents_before,
                         "an over-budget call must not leave an intent")

    def test_intent_append_failure_leaves_no_charge(self):
        # RC01: the reservation and the intent are one transaction. If the
        # durable intent cannot be written, no budget fact exists either, so
        # there is nothing to refund and the call must never be sent.
        from unittest import mock

        from arena.runtime import events as events_module

        with mock.patch.object(events_module, "_write_event", side_effect=RuntimeError("disk down")):
            with self.assertRaises(RuntimeError):
                reserve_external_call(
                    self.run, self.ledger, stage="judge", kind="api", request={"p": 7},
                )
        self.assertEqual(self.ledger.metrics["logical_stage_calls"], 0)

    def test_settlement_rejects_unknown_statuses(self):
        ticket = reserve_external_call(self.run, self.ledger, stage="j", kind="api", request={"p": 8})
        with self.assertRaises(TicketError):
            settle_external_call(self.run, ticket, status="business_ok")


if __name__ == "__main__":
    unittest.main()
