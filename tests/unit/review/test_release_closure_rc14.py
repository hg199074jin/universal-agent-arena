"""RC14: deterministic support rules must not contradict true claims.

The second real Standard run (run 20261206-025445-c50d4b3c) produced 16
supported claims, but the L3/L4 layer contradicted two true ones:

* B:F02 ("INV-002 appears twice") cited P-001/P-004 as context rows; the
  duplicate rule treated any cited row from another invoice as a contradiction.
* B:F03 (ledger entries total 100,000 vs register 130,000) cited payment and
  ledger rows; the total rule summed the payment rows and compared them to the
  ledger subtotal.

Both were false contradictions caused by the rule, not by the claim. These
tests pin the corrected scoping: a claim decides against the cited rows that
carry its claimed identity, and a total is only recomputed within one source.
"""
import unittest

from arena.review.support import (
    CONTRADICTED,
    SUFFICIENT,
    SUPPORTED,
    deterministic_support,
    evaluate_support,
)

PAYMENT_COLUMNS = ["payment_id", "date", "amount_usd", "invoice_id", "bank_ref"]
LEDGER_COLUMNS = [
    "entry_id", "date", "account", "debit_usd", "credit_usd",
    "invoice_id", "bank_ref", "description",
]
FILES = [
    {"relative_path": "payments.csv", "columns": PAYMENT_COLUMNS},
    {"relative_path": "ledger.csv", "columns": LEDGER_COLUMNS},
]


def _anchor(path, row_id, row, anchor_id):
    return {
        "anchor_id": anchor_id,
        "locator_type": "csv",
        "locator_payload": {"path": path, "row_id": row_id},
        "excerpt_or_value": row,
    }


ANCHORS = {
    "A-p1": _anchor("payments.csv", "r1", "P-001,2026-10-15,50000,INV-001,BT-001", "A-p1"),
    "A-p2": _anchor("payments.csv", "r2", "P-002,2026-11-15,30000,INV-002,BT-002", "A-p2"),
    "A-p3": _anchor("payments.csv", "r3", "P-003,2026-11-20,30000,INV-002,BT-003", "A-p3"),
    "A-p4": _anchor("payments.csv", "r4", "P-004,2026-11-28,20000,INV-003,BT-004", "A-p4"),
    "A-l1": _anchor("ledger.csv", "r1", "L-001,2026-10-15,Accounts Receivable,50000,0,INV-001,BT-001,Contract payment", "A-l1"),
    "A-l2": _anchor("ledger.csv", "r2", "L-002,2026-11-15,Accounts Receivable,30000,0,INV-002,BT-002,Contract payment", "A-l2"),
    "A-l3": _anchor("ledger.csv", "r3", "L-003,2026-11-28,Accounts Receivable,20000,0,INV-003,BT-004,Contract payment", "A-l3"),
}


def _claim(statement, refs):
    return {
        "claim_id": "T:1",
        "statement": statement,
        "evidence_refs": [{"anchor_id": ref} for ref in refs],
    }


SUPPORTED_VERDICT = {
    "support": "supported",
    "sufficiency": "sufficient",
    "reason": "the independent evaluator verified the claim",
}


class DuplicateScopingTests(unittest.TestCase):
    def test_context_rows_do_not_contradict_a_real_duplicate(self):
        claim = _claim(
            "Invoice INV-002 appears twice in the payment register: P-002 and P-003.",
            ["A-p1", "A-p2", "A-p3", "A-p4"],
        )
        outcome = deterministic_support(claim, ANCHORS, FILES)
        self.assertEqual(outcome["support_status"], SUPPORTED, outcome["reason"])
        self.assertEqual(outcome["sufficiency_status"], SUFFICIENT)

    def test_only_one_matching_row_still_contradicts_the_duplicate(self):
        claim = _claim(
            "Invoice INV-002 appears twice in the payment register: P-002 and P-003.",
            ["A-p1", "A-p2"],
        )
        outcome = deterministic_support(claim, ANCHORS, FILES)
        self.assertEqual(outcome["support_status"], CONTRADICTED, outcome["reason"])
        self.assertIn("only 1", outcome["reason"])

    def test_one_payment_plus_its_ledger_row_is_not_a_duplicate(self):
        # The same payment seen in two registers is still one payment. The old
        # pair-count treated the payment row and the ledger row as two paid
        # rows because both carry INV-002.
        claim = _claim(
            "Invoice INV-002 appears twice in two registers: P-002 and ledger L-002.",
            ["A-p2", "A-l2"],
        )
        outcome = deterministic_support(claim, ANCHORS, FILES)
        self.assertEqual(outcome["support_status"], CONTRADICTED, outcome["reason"])
        self.assertIn("no single cited source", outcome["reason"])

    def test_evaluator_support_survives_the_scoped_rule(self):
        claim = _claim(
            "INV-002 appears twice for USD 30,000 each; a possible duplicate payment requires investigation.",
            ["A-p1", "A-p2", "A-p3", "A-p4"],
        )
        outcome = evaluate_support(claim, ANCHORS, FILES, evaluator_verdict=SUPPORTED_VERDICT)
        self.assertEqual(outcome["support_status"], SUPPORTED, outcome["reason"])


class MixedSourceTotalTests(unittest.TestCase):
    def test_ledger_vs_register_total_is_not_summed_across_sources(self):
        claim = _claim(
            "The ledger's three payment entries total USD 100,000, USD 30,000 below the register.",
            ["A-p1", "A-p2", "A-p3", "A-l1", "A-l2", "A-l3"],
        )
        outcome = deterministic_support(claim, ANCHORS, FILES)
        self.assertEqual(outcome["support_status"], "unresolved", outcome["reason"])
        evaluated = evaluate_support(claim, ANCHORS, FILES, evaluator_verdict=SUPPORTED_VERDICT)
        self.assertEqual(evaluated["support_status"], SUPPORTED, evaluated["reason"])

    def test_single_source_total_is_still_recomputed(self):
        claim = _claim("The payment register totals USD 130,000.", ["A-p1", "A-p2", "A-p3", "A-p4"])
        outcome = deterministic_support(claim, ANCHORS, FILES)
        self.assertEqual(outcome["support_status"], SUPPORTED, outcome["reason"])
        self.assertIn("130000.00", outcome["reason"])

    def test_single_source_wrong_total_is_still_contradicted(self):
        claim = _claim("The payment register totals USD 120,000.", ["A-p1", "A-p2", "A-p3", "A-p4"])
        outcome = deterministic_support(claim, ANCHORS, FILES)
        self.assertEqual(outcome["support_status"], CONTRADICTED, outcome["reason"])


if __name__ == "__main__":
    unittest.main()
