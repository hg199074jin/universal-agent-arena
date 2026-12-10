"""BA02/BA-T04/T05: deterministic checks fail closed on negative cases."""
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from arena.evidence.checks import (
    check_decimal_total,
    check_duplicates,
    check_existence,
    check_accuracy,
)


def _sha(data: bytes) -> str:
    import hashlib

    return hashlib.sha256(data).hexdigest()


class ExistenceCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.path = self.root / "ledger.csv"
        self.path.write_text("date,amount\n2026-01,10\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_existence_verifies_matching_hash(self):
        import hashlib

        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        check = check_existence(anchor_id="A1", relative_path="ledger.csv", source_hash=digest, root=self.root)
        self.assertEqual(check["status"], "verified")
        self.assertEqual(check["layer"], "L1")

    def test_existence_without_root_is_unresolved(self):
        import hashlib

        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        check = check_existence(anchor_id="A1", relative_path="ledger.csv", source_hash=digest)
        self.assertEqual(check["status"], "unresolved")

    def test_existence_rejects_changed_original(self):
        before = self.path.read_bytes()
        try:
            self.path.write_text("date,amount\n2026-01,999\n")
            check = check_existence(anchor_id="A1", relative_path="ledger.csv", source_hash=_sha(before), root=self.root)
            self.assertEqual(check["status"], "rejected")
        finally:
            self.path.write_bytes(before)

    def test_existence_unsupported_when_hash_missing(self):
        check = check_existence(anchor_id="A1", relative_path="missing.csv", source_hash=None)
        self.assertEqual(check["status"], "unsupported")


class AccuracyCheckTests(unittest.TestCase):
    def test_accuracy_passes_when_excerpt_matches(self):
        import hashlib

        excerpt = "alpha,10"
        check = check_accuracy(
            claim_id="c1",
            excerpt=excerpt,
            content_hash=hashlib.sha256(excerpt.encode()).hexdigest(),
            text="alpha,10\nbeta,20\n",
            locator_payload={"path": "p.csv", "row_id": "r2", "row_hash": None},
        )
        self.assertEqual(check["status"], "verified")
        self.assertEqual(check["layer"], "L2")

    def test_accuracy_rejects_when_text_does_not_contain_excerpt(self):
        check = check_accuracy(
            claim_id="c1",
            excerpt="alpha,99",
            content_hash="x",
            text="alpha,10\n",
            locator_payload={"path": "p.csv"},
        )
        self.assertEqual(check["status"], "rejected")


class DecimalCheckTests(unittest.TestCase):
    def test_decimal_total_matches(self):
        check = check_decimal_total(
            claim_id="c1",
            values=[Decimal("10.10"), Decimal("20.20")],
            claimed=Decimal("30.30"),
            unit="CNY",
        )
        self.assertEqual(check["status"], "verified")
        self.assertEqual(Decimal(check["expected"]), Decimal("30.30"))

    def test_decimal_total_rejects_rounding_drift(self):
        check = check_decimal_total(
            claim_id="c1",
            values=[Decimal("10.105"), Decimal("20.205")],
            claimed=Decimal("30.30"),
            unit="CNY",
        )
        self.assertEqual(check["status"], "rejected")
        self.assertEqual(Decimal(check["expected"]), Decimal("30.31"))

    def test_decimal_unit_mismatch_is_rejected(self):
        check = check_decimal_total(
            claim_id="c1",
            values=[Decimal("10")],
            claimed=Decimal("10"),
            unit="USD",
            expected_unit="CNY",
        )
        self.assertEqual(check["status"], "rejected")


class DuplicateCheckTests(unittest.TestCase):
    def test_same_amount_is_not_duplicate_payment(self):
        records = [
            {"payer": "alpha", "date": "2026-01-01", "invoice": "i1", "amount": Decimal("10")},
            {"payer": "alpha", "date": "2026-01-01", "invoice": "i2", "amount": Decimal("10")},
        ]
        check = check_duplicates(claim_id="c1", records=records, amount_key="amount")
        self.assertEqual(check["status"], "verified")  # distinct invoices → not duplicates

    def test_true_duplicate_is_flagged(self):
        records = [
            {"payer": "alpha", "date": "2026-01-01", "invoice": "i1", "amount": Decimal("10")},
            {"payer": "alpha", "date": "2026-01-01", "invoice": "i1", "amount": Decimal("10")},
        ]
        check = check_duplicates(claim_id="c1", records=records, amount_key="amount")
        self.assertEqual(check["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
