"""BA03/BA-T08: rubric validation — weights sum 100, monotonic, veto rules."""
import unittest

from arena.review.rubric import DEFAULT_DIMENSIONS, RubricError, build_rubric, validate_rubric


class RubricTests(unittest.TestCase):
    def test_default_dimensions_valid_and_monotonic(self):
        self.assertEqual(sum(d["weight"] for d in DEFAULT_DIMENSIONS), 100)
        weights = [d["weight"] for d in DEFAULT_DIMENSIONS]
        self.assertTrue(all(a >= b for a, b in zip(weights, weights[1:])))

    def test_built_rubric_passes_validation(self):
        rubric = build_rubric("Document")
        validate_rubric(rubric)
        self.assertEqual(rubric["defaults"]["Build"], [30, 25, 20, 15, 10])

    def test_weights_not_summing_to_100_rejected(self):
        rubric = {"rubric_id": "r", "version": "1", "dimensions": [{"id": "a", "weight": 60}, {"id": "b", "weight": 50}], "veto_rules": [], "anchors_monotonic": True, "defaults": {}}
        with self.assertRaises(RubricError):
            validate_rubric(rubric)

    def test_non_monotonic_weights_rejected(self):
        rubric = {"rubric_id": "r", "version": "1", "dimensions": [{"id": "a", "weight": 10}, {"id": "b", "weight": 90}], "veto_rules": [], "anchors_monotonic": True, "defaults": {}}
        with self.assertRaises(RubricError):
            validate_rubric(rubric)

    def test_duplicate_dimension_rejected(self):
        rubric = {"rubric_id": "r", "version": "1", "dimensions": [{"id": "a", "weight": 50}, {"id": "a", "weight": 50}], "veto_rules": [], "anchors_monotonic": True, "defaults": {}}
        with self.assertRaises(RubricError):
            validate_rubric(rubric)

    def test_anchors_monotonic_false_rejected(self):
        rubric = {"rubric_id": "r", "version": "1", "dimensions": [{"id": "a", "weight": 100}], "veto_rules": [], "anchors_monotonic": False, "defaults": {}}
        with self.assertRaises(RubricError):
            validate_rubric(rubric)


if __name__ == "__main__":
    unittest.main()
