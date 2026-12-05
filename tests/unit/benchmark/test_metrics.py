"""Metric primitives — one definition, honest denominators.

S17 removed the second score model that used to live here (``MetricsInput`` +
``snapshot``: TP deduplicated globally, FP = every rejected point). Those
formulas contradicted 11 §1 / S15 and gave the CLI, Web and export two different
ways to arrive at a number. The scoring authority is
``arena.benchmark.aggregation.evaluate``; what remains are the primitives it
uses, tested here directly.
"""
import unittest

from arena.benchmark import aggregation, metrics
from arena.benchmark.metrics import (
    METRIC_DEFINITION_VERSION,
    MIN_EVALUABLE_SAMPLES,
    MappingInput,
    attempt_denominators,
    unique_contribution,
    win_rate,
)


class SingleDefinitionTests(unittest.TestCase):
    def test_aggregation_uses_the_one_constant(self):
        # A second constant would let the surfaces drift apart again.
        self.assertIs(aggregation.METRIC_DEFINITION_VERSION, METRIC_DEFINITION_VERSION)
        self.assertEqual(METRIC_DEFINITION_VERSION, "1.3")


class UniqueContributionTests(unittest.TestCase):
    def test_unique_contribution_shows_denominator(self):
        mappings = [
            MappingInput("w1", "p1", "confirmed"),
            MappingInput("w1", "p2", "confirmed"),
            MappingInput("w2", "p3", "confirmed"),
            MappingInput("w2", "p1", "confirmed"),  # shared point: not unique
        ]
        result = unique_contribution(mappings)
        rows = {row["candidate"]: row for row in result["rows"]}
        self.assertEqual(rows["w1"]["unique_points"], 1)  # only p2 is exclusive
        self.assertEqual(rows["w1"]["denominator"], 3)
        self.assertAlmostEqual(rows["w1"]["share"], 1 / 3)

    def test_no_verified_points(self):
        result = unique_contribution([])
        self.assertEqual(result["status"], "no_verified_points")
        self.assertEqual(result["rows"], [])


class WinRateTests(unittest.TestCase):
    def test_non_rankable_strategies_never_rank(self):
        for strategy in ("review", "team", "debate", "direct"):
            result = win_rate(
                strategy=strategy, race_type="Mission", rankable=True,
                outcomes=[{"decided": True, "outcome": "win"}],
            )
            self.assertIsNone(result["win_rate"])
            self.assertEqual(result["status"], "not_rankable")

    def test_quorum_gate_blocks_ranking(self):
        result = win_rate(
            strategy="race", race_type="Mission", rankable=False,
            outcomes=[{"decided": True, "outcome": "win"}],
        )
        self.assertIsNone(result["win_rate"])
        self.assertEqual(result["status"], "not_rankable")

    def test_fixed_tie_rule_keeps_ties_in_the_denominator(self):
        result = win_rate(
            strategy="race", race_type="Mission", rankable=True,
            outcomes=[
                {"decided": True, "outcome": "win"},
                {"decided": True, "outcome": "tie"},
            ],
        )
        self.assertAlmostEqual(result["win_rate"], 0.5)
        self.assertEqual(result["ties"], 1)
        self.assertEqual(result["decided"], 2)

    def test_race_type_is_never_pooled(self):
        result = win_rate(
            strategy="race", race_type="Mission", rankable=True,
            outcomes=[
                {"decided": True, "outcome": "win", "race_type": "Mission"},
                {"decided": True, "outcome": "loss", "race_type": "Track"},
            ],
        )
        self.assertEqual(result["decided"], 1)

    def test_partial_quorum_is_counted_separately(self):
        result = win_rate(
            strategy="race", race_type="Mission", rankable=True,
            outcomes=[
                {"decided": True, "outcome": "tie"},
                {"decided": False, "outcome": "partial_quorum"},
            ],
        )
        self.assertEqual(result["ties"], 1)
        self.assertEqual(result["partial_quorum"], 1)


class DenominatorTests(unittest.TestCase):
    # The cold-start rule ("no recommendation from a small sample") is enforced
    # by build_leaderboard's evaluable-sample gate and tested there; the unwired
    # helper that duplicated it was removed rather than left test-only.

    def test_attempt_denominators_cover_all_eligible(self):
        attempts = [
            {"status": "completed"}, {"status": "failed"}, {"status": "timeout"},
            {"status": "absent"}, {"status": "cancelled"},
        ]
        result = attempt_denominators(attempts)
        self.assertEqual(result["total"], 5)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["timeout"], 1)


if __name__ == "__main__":
    unittest.main()
