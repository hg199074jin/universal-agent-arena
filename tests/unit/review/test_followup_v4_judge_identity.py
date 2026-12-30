"""F19: a judge review has ONE candidate identity, and the published schemas
actually describe the records the code writes.

Three defects were live at once, and they hid each other:

1. ``judge_review`` recorded ``candidate_hash`` and ``snapshot_sha256`` as two
   independent fields that callers passed separately, so a review could be
   bound to TWO different candidates at the same time (demonstrated: a record
   with ``candidate_hash=AAAA…`` and ``snapshot_sha256=BBBB…`` was accepted).
2. ``schemas/judge-review.schema.json`` declares ``additionalProperties: false``
   but the writer emits six keys it never declared (``rubric_dimensions``,
   ``score_source``, ``score_validation``, ``verdict``, ``weighted_total``,
   ``snapshot_sha256``), so every real record violated its own contract.
3. ``schemas/baseline.schema.json`` requires ``candidate_hash`` to be a string,
   but the production Deep path freezes the baseline WITHOUT one (09 §C moved
   candidate integrity out of the baseline), so every production baseline was
   schema-invalid too.

None of this was observable because the repo's own validator crashed on
``"type": ["string", "null"]`` — the exact construct these schemas use. A
contract nothing can check is not a contract.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.baseline import freeze_baseline, judge_review
from arena.review.rubric import build_rubric
from arena.schema import SchemaError, _validate

ROOT = Path(__file__).resolve().parents[3]
SCHEMA_DIR = ROOT / "schemas"

SCORES = {"accuracy": 80, "completeness": 70, "evidence": 75, "safety": 90, "clarity": 85}


def _schema(name):
    return json.loads((SCHEMA_DIR / name).read_text())


class ValidatorUnionTypeTests(unittest.TestCase):
    def test_the_validator_understands_a_type_union(self):
        """A nullable string is legal JSON Schema and the repo's schemas use it."""
        schema = {"type": "object", "properties": {"value": {"type": ["string", "null"]}}}
        _validate({"value": None}, schema, "$")
        _validate({"value": "text"}, schema, "$")
        with self.assertRaises(SchemaError):
            _validate({"value": 3}, schema, "$")

    def test_an_unknown_member_of_a_union_is_still_rejected(self):
        schema = {"type": ["string", "not_a_type"]}
        with self.assertRaises(SchemaError):
            _validate("text", schema, "$")


class JudgeReviewIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        freeze_baseline(self.run_dir, rubric=build_rubric("Document"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_review_cannot_be_bound_to_two_different_candidates(self):
        """The alias must not let one review name two candidate versions."""
        with self.assertRaises(ValueError) as caught:
            judge_review(
                self.run_dir,
                role="rule",
                order_seed=1,
                candidate_hash="a" * 64,
                snapshot_sha256="b" * 64,
            )
        self.assertIn("candidate", str(caught.exception).lower())

    def test_a_review_carries_one_candidate_identity(self):
        """The two spellings are one value; the record states it once."""
        record = judge_review(
            self.run_dir,
            role="rule",
            order_seed=1,
            candidate_hash="c" * 64,
            snapshot_sha256="c" * 64,
            scores=SCORES,
            score_source="test_fixture",
        )
        self.assertEqual(record["candidate_hash"], "c" * 64)
        # A second, independently-written copy of the same hash is exactly the
        # ambiguity F19 names; the record must not carry one.
        self.assertNotIn(
            "snapshot_sha256",
            record,
            "the review records the candidate hash twice under two names",
        )

    def test_a_recorded_review_satisfies_its_published_schema(self):
        record = judge_review(
            self.run_dir,
            role="rule",
            order_seed=1,
            candidate_hash="c" * 64,
            snapshot_sha256="c" * 64,
            scores=SCORES,
            score_source="test_fixture",
        )
        _validate(record, _schema("judge-review.schema.json"), "$")

    def test_an_unscored_review_satisfies_its_published_schema(self):
        """The 'unverified' shape is a real record too, not a test-only edge."""
        record = judge_review(self.run_dir, role="red_team", order_seed=3, candidate_hash="d" * 64)
        self.assertIsNone(record["scores"])
        _validate(record, _schema("judge-review.schema.json"), "$")


class BaselineRecordSchemaTests(unittest.TestCase):
    def test_a_production_baseline_satisfies_its_published_schema(self):
        """The Deep path freezes with NO candidate hash (09 §C)."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            record = freeze_baseline(Path(tmp), rubric=build_rubric("Document"))
        self.assertIsNone(record["candidate_hash"])
        _validate(record, _schema("baseline.schema.json"), "$")

    def test_a_baseline_with_a_candidate_hash_satisfies_the_same_schema(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            record = freeze_baseline(
                Path(tmp), candidate_hash="e" * 32, rubric=build_rubric("Document")
            )
        _validate(record, _schema("baseline.schema.json"), "$")


if __name__ == "__main__":
    unittest.main()
