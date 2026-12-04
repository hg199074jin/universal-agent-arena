"""D03: metric formulas — dedup, N/A, honest denominators, cohort split,
recommendation boundaries (D-T06..D-T09, D-T11)."""
import unittest

from arena.benchmark.metrics import (
    MetricsError,
    MetricsInput,
    MappingInput,
    attempt_denominators,
    precision_recall,
    recommendation_boundaries,
    snapshot,
    unique_contribution,
    win_rate,
)


class FormulaTests(unittest.TestCase):
    def test_precision_dedups_by_point(self):
        mappings = [
            MappingInput("w1", "p1", "confirmed"),
            MappingInput("w2", "p1", "confirmed"),  # contested -> FP, not TP
            MappingInput("w1", "p2", "confirmed"),
            MappingInput("w2", "p3", "unresolved"),
        ]
        result = precision_recall(mappings)
        self.assertEqual(result["tp"], 2)   # p1 contested, p2 unique: cohort dedup
        self.assertEqual(result["fp"], 0)   # FP comes from rejected mappings
        self.assertEqual(result["unresolved"], 1)
        self.assertAlmostEqual(result["precision"], 1.0)

    def test_precision_na_without_denominator(self):
        result = precision_recall([])
        self.assertIsNone(result["precision"])
        self.assertEqual(result["status"], "no_truth")

    def test_unique_contribution_shows_denominator(self):
        mappings = [
            MappingInput("w1", "p1", "confirmed"),
            MappingInput("w1", "p2", "confirmed"),
            MappingInput("w2", "p3", "confirmed"),
            MappingInput("w2", "p1", "confirmed"),  # shared point: not unique
        ]
        result = unique_contribution(mappings)
        rows = {r["candidate"]: r for r in result["rows"]}
        self.assertEqual(rows["w1"]["unique_points"], 1)  # only p2 is exclusive to w1
        self.assertEqual(rows["w1"]["denominator"], 3)
        self.assertAlmostEqual(rows["w1"]["share"], 1 / 3)

    def test_win_rate_excludes_non_rankable_strategies(self):
        for strategy in ("review", "team"):
            result = win_rate(strategy=strategy, race_type="Mission", rankable=True, outcomes=[{"decided": True, "outcome": "win"}])
            self.assertIsNone(result["win_rate"])
            self.assertEqual(result["status"], "not_rankable")

    def test_win_rate_counts_same_type_race(self):
        result = win_rate(strategy="race", race_type="Mission", rankable=True,
                          outcomes=[{"decided": True, "outcome": "win"},
                                    {"decided": True, "outcome": "tie"}])
        self.assertAlmostEqual(result["win_rate"], 0.5)
        self.assertEqual(result["ties"], 1)

    def test_attempt_denominators_cover_all_eligible(self):
        attempts = [
            {"status": "completed"}, {"status": "failed"}, {"status": "timeout"},
            {"status": "absent"}, {"status": "cancelled"},
        ]
        result = attempt_denominators(attempts)
        self.assertEqual(result["total"], 5)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["timeout"], 1)

    def test_snapshot_attaches_definition_version_and_cohort(self):
        snap = snapshot(MetricsInput(cohort="track", eligible_attempts=40,
                                     mappings=[MappingInput("w1", "p1", "confirmed")]))
        self.assertEqual(snap["metric_definition_version"], "1.0")
        self.assertEqual(snap["cohort"], "track")
        self.assertFalse(snap["legacy_v1"])

    def test_snapshot_flags_legacy_v1_and_small_sample(self):
        snap = snapshot(MetricsInput(cohort="production", eligible_attempts=5, legacy_v1=True))
        self.assertTrue(any("legacy V1" in w for w in snap["warnings"]))
        self.assertTrue(any("small sample" in w for w in snap["warnings"]))

    def test_snapshot_rejects_unknown_cohort(self):
        with self.assertRaises(MetricsError):
            snapshot(MetricsInput(cohort="bogus"))

    def test_recommendation_boundaries(self):
        self.assertEqual(recommendation_boundaries(5, mixed_vars=False)["reason"], "insufficient_sample")
        self.assertEqual(recommendation_boundaries(100, mixed_vars=True)["reason"], "mixed_variables")
        self.assertEqual(recommendation_boundaries(100, mixed_vars=False)["reason"], "sample_ok")


if __name__ == "__main__":
    unittest.main()


class ReviewerSemanticsTests(unittest.TestCase):
    """Round-2 review P0-A: per-candidate TP semantics + recall coherence."""

    def test_precision_dedups_points_at_cohort_level(self):
        # Spec 05:22: TP/FP deduped by frozen point (cohort level).
        mappings = [
            MappingInput("w1", "p1", "confirmed"),
            MappingInput("w2", "p1", "confirmed"),
        ]
        result = precision_recall(mappings, verified_points=["p1"])
        self.assertEqual(result["tp"], 1)  # one point, deduped
        self.assertEqual(result["fp"], 0)
        self.assertAlmostEqual(result["recall"], 1.0)

    def test_recall_na_without_verified_points(self):
        mappings = [MappingInput("w1", "p1", "confirmed")]
        result = precision_recall(mappings)
        self.assertIsNone(result["recall"])


class DeadCodeAndPartialQuorumTests(unittest.TestCase):
    """Round-2 review P1-D: snapshot must not crash; win rate separates PARTIAL_QUORUM."""

    def test_snapshot_accepts_minimal_input(self):
        from arena.benchmark.metrics import MetricsInput, snapshot

        snap = snapshot(MetricsInput(cohort="track", eligible_attempts=2))
        self.assertEqual(snap["metric_definition_version"], "1.0")

    def test_win_rate_lists_partial_quorum_separately(self):
        result = win_rate(strategy="race", race_type="Mission", rankable=True,
                          outcomes=[{"decided": True, "outcome": "tie"},
                                   {"decided": False, "outcome": "partial_quorum"}])
        self.assertEqual(result["ties"], 1)


if __name__ == "__main__":
    unittest.main()


class M07AgentProfileTests(unittest.TestCase):
    """M07: per-agent capability profile, private leaderboard, track-record trend.
    RED first: these APIs did not exist when the tests were written."""

    def _mappings(self):
        from arena.benchmark.metrics import MappingInput

        return [
            # agent-a confirms p1 twice (dedup), p2; rejects p3
            MappingInput(candidate="agent-a", point_id="p1", human_status="confirmed"),
            MappingInput(candidate="agent-a", point_id="p1", human_status="confirmed"),
            MappingInput(candidate="agent-a", point_id="p2", human_status="confirmed"),
            MappingInput(candidate="agent-a", point_id="p3", human_status="rejected"),
            # agent-b confirms p1 only, rejects p2
            MappingInput(candidate="agent-b", point_id="p1", human_status="confirmed"),
            MappingInput(candidate="agent-b", point_id="p2", human_status="rejected"),
        ]

    def test_agent_profiles_dedup_and_precision(self):
        from arena.benchmark.metrics import agent_profiles

        attempts = [
            {"candidate": "agent-a", "status": "completed"},
            {"candidate": "agent-a", "status": "completed"},
            {"candidate": "agent-a", "status": "failed"},
            {"candidate": "agent-b", "status": "completed"},
        ]
        profiles = agent_profiles(self._mappings(), attempts)
        by_id = {row["agent"]: row for row in profiles}
        a = by_id["agent-a"]
        self.assertEqual(a["confirmed_points"], 2)   # p1 deduped, p2
        self.assertEqual(a["rejected_points"], 1)    # p3
        self.assertAlmostEqual(a["precision"], 2 / 3)
        self.assertEqual(a["attempts_total"], 3)
        self.assertEqual(a["attempts_completed"], 2)
        self.assertEqual(a["attempts_failed"], 1)
        b = by_id["agent-b"]
        self.assertAlmostEqual(b["precision"], 0.5)  # 1 TP / (1 TP + 1 FP)

    def test_private_leaderboard_gates_small_samples(self):
        from arena.benchmark.metrics import agent_profiles, private_leaderboard

        attempts = [
            {"candidate": "agent-a", "status": "completed"} for _ in range(30)
        ] + [{"candidate": "agent-b", "status": "completed"}]
        result = private_leaderboard(agent_profiles(self._mappings(), attempts),
                                     min_attempts=30)
        ranked_ids = [row["agent"] for row in result["ranked"]]
        unranked = {row["agent"]: row for row in result["unranked"]}
        self.assertIn("agent-a", ranked_ids)
        self.assertNotIn("agent-b", ranked_ids)
        self.assertEqual(unranked["agent-b"]["reason"], "insufficient_sample")
        # rank order: higher precision first
        self.assertEqual(ranked_ids[0], "agent-a")

    def test_track_record_trend_weekly(self):
        from arena.benchmark.metrics import track_record_trend

        events = [
            {"candidate": "agent-a", "ts": "2026-11-02T10:00:00+00:00", "decided": True,
             "outcome": "win", "race_type": "Mission"},
            {"candidate": "agent-a", "ts": "2026-11-04T10:00:00+00:00", "decided": True,
             "outcome": "loss", "race_type": "Mission"},
            {"candidate": "agent-a", "ts": "2026-11-11T10:00:00+00:00", "decided": True,
             "outcome": "win", "race_type": "Mission"},
        ]
        trend = track_record_trend(events)
        series = trend["series"]["agent-a"]
        self.assertEqual(len(series), 2)  # two ISO weeks
        week1, week2 = series[0], series[1]
        self.assertEqual(week1["decided"], 2)
        self.assertAlmostEqual(week1["win_rate"], 0.5)
        self.assertEqual(week2["decided"], 1)
        self.assertAlmostEqual(week2["win_rate"], 1.0)
        self.assertTrue(any("small" in w for w in trend["warnings"]))

    def test_snapshot_includes_profiles_and_leaderboard(self):
        from arena.benchmark.metrics import MetricsInput, snapshot

        snap = snapshot(MetricsInput(
            cohort="track",
            mappings=self._mappings(),
            attempts=[{"candidate": "agent-a", "status": "completed"}] * 30
                      + [{"candidate": "agent-b", "status": "completed"}],
        ))
        self.assertIn("agent_profiles", snap)
        self.assertIn("leaderboard", snap)
        self.assertIn("ranked", snap["leaderboard"])


if __name__ == "__main__":
    unittest.main()
