"""S15 / F-R08: metrics are per EVALUATION UNIT, with honest denominators.

Three business defects were live, all reproduced before the fix:

1. ``evaluate`` computed recall over the whole frozen oracle even when most
   oracle points had never been reviewed. Oracle=10 points with only 2
   human-confirmed produced ``recall=0.2`` — a number that reads as "the system
   found 20% of the truth" when in fact 8 points were never adjudicated. The
   spec is explicit: 只人工确认2个，剩余待核对 → recall null，不能20%.

2. ``evaluate`` deduplicated points GLOBALLY, so two different trials that each
   correctly found point A collapsed into one TP. 两个 trial 各命中 A，应两个
   评测单位.

3. Completeness was INFERRED from point coverage, so 完整评估无发现 could never
   report recall 0 (with no mapping there was nothing to observe). 11 §1:
   "complete 只能由明确的完成动作产生".

An evaluation unit is (track/version, trial, candidate, oracle version). A unit
is COMPLETE only when an explicit completion record says so — and that record is
refused unless every oracle point and every expected claim was reviewed. An
incomplete unit reports coverage and pending work, never FN or recall.
"""
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.aggregation import evaluate, evaluate_units
from arena.benchmark.mappings import (
    MappingError,
    complete_evaluation,
    confirm_mapping,
    evaluation_key,
    propose_mapping,
    reject_mapping,
)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _confirm(self, trial, point_id, *, run_id=None, candidate="claude", track="t1"):
        mapping = propose_mapping(
            self.root,
            track_ref=track,
            trial=trial,
            run_id=run_id or f"run-{trial}",
            candidate=candidate,
            point_id=point_id,
            oracle_version="v1",
        )
        return confirm_mapping(
            self.root,
            mapping_id=mapping["mapping_id"],
            reviewer="human",
            channel="cli",
            reviewed_hash="h" * 16,
            reason="matches the frozen oracle point",
        )

    def _reject(self, trial, point_id, *, run_id=None, candidate="claude", track="t1"):
        mapping = propose_mapping(
            self.root,
            track_ref=track,
            trial=trial,
            run_id=run_id or f"run-{trial}",
            candidate=candidate,
            point_id=point_id,
            oracle_version="v1",
        )
        return reject_mapping(
            self.root,
            mapping_id=mapping["mapping_id"],
            reviewer="human",
            reason="the claim does not match this point",
        )

    def _complete(
        self,
        trial,
        oracle,
        *,
        confirmed=(),
        candidate="claude",
        track="t1",
        run_id=None,
        reason="reviewed every point",
    ):
        return complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="track",
                track_id=track,
                trial_id=trial,
                # The completion names the run whose mappings it reviewed —
                # the unit identity includes run/attempt (11 §1).
                run_id=run_id or f"run-{trial}",
                candidate_id=candidate,
                oracle_version="v1",
            ),
            oracle_points=list(oracle),
            reviewed_point_ids=list(oracle),
            confirmed_point_ids=list(confirmed),
            confirmed_false_claim_ids=[],
            actor="human",
            channel="cli",
            reason=reason,
        )


class IncompleteEvaluationTests(_Base):
    def test_two_confirmed_of_ten_is_null_recall_not_twenty_percent(self):
        """The exact S15 case: 10 oracle points, only 2 adjudicated."""
        oracle = [f"O{i}" for i in range(1, 11)]
        self._confirm("T1", "O1")
        self._confirm("T1", "O2")

        result = evaluate(self.root, cohort="track", oracle_points=oracle)

        self.assertIsNone(
            result["recall"],
            "recall was computed from a partially reviewed oracle (must be null)",
        )
        self.assertIsNone(result["fn"], "FN is only meaningful for a complete evaluation")
        self.assertEqual(result["tp"], 2)
        self.assertEqual(result["oracle_points"], 10)
        self.assertEqual(result["adjudicated_points"], 2)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["coverage"]["pending_points"], 8)

    def test_completion_is_refused_while_points_are_unreviewed(self):
        """A partial review cannot declare itself complete."""
        oracle = [f"O{i}" for i in range(1, 11)]
        self._confirm("T1", "O1")
        self._confirm("T1", "O2")

        with self.assertRaises(MappingError) as caught:
            complete_evaluation(
                self.root,
                key=evaluation_key(
                    cohort="track", track_id="t1", trial_id="T1",
                    candidate_id="claude", oracle_version="v1",
                ),
                oracle_points=oracle,
                reviewed_point_ids=["O1", "O2"],
                confirmed_point_ids=["O1", "O2"],
                confirmed_false_claim_ids=[],
                actor="human",
                channel="cli",
                reason="I am done",
            )
        self.assertIn("unreviewed", str(caught.exception))
        # And nothing was recorded: the unit is still incomplete.
        self.assertEqual(evaluate(self.root, cohort="track", oracle_points=oracle)["status"], "incomplete")

    def test_completion_is_refused_with_pending_items(self):
        with self.assertRaises(MappingError) as caught:
            complete_evaluation(
                self.root,
                key=evaluation_key(
                    cohort="track", track_id="t1", trial_id="T1",
                    candidate_id="claude", oracle_version="v1",
                ),
                oracle_points=["O1"],
                reviewed_point_ids=["O1"],
                confirmed_point_ids=["O1"],
                confirmed_false_claim_ids=[],
                pending_ids=["O1"],
                actor="human",
                channel="cli",
                reason="done",
            )
        self.assertIn("pending", str(caught.exception))

    def test_a_fully_reviewed_oracle_reports_real_recall(self):
        """Positive control: complete coverage must still compute a real number."""
        oracle = ["O1", "O2", "O3"]
        self._confirm("T1", "O1")
        self._confirm("T1", "O2")
        self._reject("T1", "O3")
        self._complete("T1", oracle, confirmed=["O1", "O2"])

        result = evaluate(self.root, cohort="track", oracle_points=oracle)

        self.assertEqual(result["tp"], 2)
        self.assertEqual(result["fn"], 1)
        self.assertAlmostEqual(result["recall"], 2 / 3)
        self.assertEqual(result["status"], "ok")

    def test_a_complete_evaluation_with_no_findings_is_recall_zero(self):
        """完整评估无发现 → FN=all, recall 0 — not "no verdicts", not null."""
        oracle = ["O1", "O2", "O3"]
        for point in oracle:
            self._reject("T1", point)
        self._complete("T1", oracle, confirmed=[])

        result = evaluate(self.root, cohort="track", oracle_points=oracle)

        self.assertEqual(result["tp"], 0)
        self.assertEqual(result["fn"], 3)
        self.assertEqual(result["recall"], 0.0)
        self.assertEqual(result["status"], "ok")

    def test_a_completed_evaluation_with_no_mapping_at_all_still_counts(self):
        """The completion names the unit — no mapping is needed to be scored."""
        oracle = ["O1", "O2"]
        self._complete("T1", oracle, confirmed=[], reason="reviewed both, found nothing")

        units = evaluate_units(self.root, cohort="track", oracle_points=oracle)

        self.assertEqual(len(units), 1, "a completed evaluation vanished because it found nothing")
        self.assertEqual(units[0]["fn"], 2)
        self.assertEqual(units[0]["recall"], 0.0)
        self.assertEqual(units[0]["status"], "ok")

    def test_a_completion_cannot_assert_points_no_mapping_supports(self):
        """The completion VERIFIES its claims against the mapping store.

        Otherwise "complete" would mint true positives out of nothing and the
        score would disagree with every mapping the review actually recorded.
        """
        with self.assertRaises(MappingError) as caught:
            self._complete("T1", ["O1", "O2"], confirmed=["O1", "O2"], reason="trust me")
        self.assertIn("no confirmed mapping supports", str(caught.exception))
        self.assertEqual(evaluate(self.root, cohort="track", oracle_points=["O1", "O2"])["tp"], 0)

    def test_the_completion_denominator_wins_over_the_callers_oracle(self):
        """A completed unit is scored against the oracle it was completed on.

        Scoring it against whatever oracle a later caller passes would charge
        FN for points the reviewer never saw.
        """
        self._confirm("T1", "O1")
        self._complete("T1", ["O1"], confirmed=["O1"])

        units = evaluate_units(self.root, cohort="track", oracle_points=["O1", "O2", "O3"])

        self.assertEqual(units[0]["oracle_points"], 1)
        self.assertEqual(units[0]["oracle_source"], "completion")
        self.assertEqual(units[0]["fn"], 0)


class PerTrialUnitTests(_Base):
    def test_two_trials_hitting_the_same_point_are_two_units(self):
        self._confirm("T1", "A")
        self._confirm("T2", "A")

        units = evaluate_units(self.root, cohort="track", oracle_points=["A"])

        self.assertEqual(len(units), 2, "two trials collapsed into one evaluation unit")
        self.assertEqual([unit["tp"] for unit in units], [1, 1])
        self.assertEqual({unit["trial"] for unit in units}, {"T1", "T2"})

    def test_the_aggregate_counts_both_units(self):
        self._confirm("T1", "A")
        self._confirm("T2", "A")
        self._complete("T1", ["A"], confirmed=["A"])
        self._complete("T2", ["A"], confirmed=["A"])

        result = evaluate(self.root, cohort="track", oracle_points=["A"])

        self.assertEqual(result["tp"], 2, "the aggregate lost a trial's true positive")
        self.assertEqual(result["units_complete"], 2)

    def test_two_candidates_in_one_trial_are_two_units(self):
        """A and B answered the same trial; their results must not merge."""
        self._confirm("T1", "A", candidate="claude")
        self._reject("T1", "A", candidate="codex")

        units = evaluate_units(self.root, cohort="track", oracle_points=["A"])

        self.assertEqual(len(units), 2)
        by_candidate = {unit["candidate"]: unit for unit in units}
        self.assertEqual(by_candidate["claude"]["tp"], 1)
        self.assertEqual(by_candidate["codex"]["tp"], 0)


class FalsePositiveUnitTests(_Base):
    def test_a_rejected_mapping_is_not_automatically_a_false_positive(self):
        """A rejected mapping may be a matching error, not a false claim.

        The spec separates them: FP counts frozen false-claim units, not every
        rejected point. Counting a rejected point as FP would report a precision
        failure for what may be an adjudicator's correction.
        """
        self._confirm("T1", "O1")
        self._reject("T1", "O2")
        self._complete("T1", ["O1", "O2"], confirmed=["O1"])

        result = evaluate(self.root, cohort="track", oracle_points=["O1", "O2"])

        self.assertEqual(result["tp"], 1)
        self.assertEqual(result["fn"], 1)
        self.assertEqual(
            result["fp"], 0,
            "a rejected mapping was counted as a false positive",
        )

    def test_a_confirmed_false_claim_is_a_false_positive(self):
        mapping = propose_mapping(
            self.root,
            track_ref="t1",
            trial="T1",
            run_id="run-T1",
            candidate="claude",
            false_claim_id="X1",
            match_type="false_claim",
            oracle_version="v1",
        )
        confirm_mapping(
            self.root,
            mapping_id=mapping["mapping_id"],
            reviewer="human",
            channel="cli",
            reviewed_hash="h" * 16,
            reason="this claim is wrong",
        )
        complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="track", track_id="t1", trial_id="T1",
                run_id="run-T1", candidate_id="claude", oracle_version="v1",
            ),
            oracle_points=["O1"],
            reviewed_point_ids=["O1"],
            confirmed_point_ids=[],
            confirmed_false_claim_ids=["X1"],
            actor="human",
            channel="cli",
            reason="reviewed the oracle point and confirmed the false claim",
        )

        result = evaluate(self.root, cohort="track", oracle_points=["O1"])

        self.assertEqual(result["fp"], 1)
        self.assertEqual(result["fn"], 1)
        self.assertEqual(result["precision"], 0.0)


if __name__ == "__main__":
    unittest.main()
