"""S16 / F-R06: Production and Controlled cohorts are really separate.

The defect: ``evaluate(root, cohort=...)`` only relabelled its output. Both
cohorts returned identical numbers because the parameter never filtered a
single fact — so a report could claim a controlled-benchmark result that was
actually an ordinary production run.

The contract (05 §2) is explicit:
- controlled trials belong ONLY to the track cohort, ordinary production runs
  ONLY to production;
- a record that cannot be attributed is reported as ``unknown``, never folded
  into whichever cohort the caller asked for;
- run terminal state is NOT evaluation completeness (different questions);
- failed / cancelled / timeout / absent trials stay in the denominator;
- ``evaluate(root, cohort, scope)`` really filters, and a scoped caller only
  ever sees its own authorized data.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.aggregation import evaluate, load_catalog_facts
from arena.benchmark.mappings import (
    MappingError,
    complete_evaluation,
    confirm_mapping,
    evaluation_key,
    list_mappings,
    propose_mapping,
)
from arena.runtime.events import append
from arena.storage.catalog import register_run


ORACLE = ["P-1", "P-2"]


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _confirm(self, *, track="", trial="", run_id, candidate, point):
        mapping = propose_mapping(
            self.root,
            track_ref=track,
            trial=trial,
            run_id=run_id,
            candidate=candidate,
            point_id=point,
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

    def _complete(self, *, cohort, track=None, trial=None, run_id=None, candidate, confirmed):
        return complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort=cohort,
                track_id=track,
                trial_id=trial,
                run_id=run_id,
                candidate_id=candidate,
                oracle_version="v1",
            ),
            oracle_points=ORACLE,
            reviewed_point_ids=ORACLE,
            confirmed_point_ids=confirmed,
            confirmed_false_claim_ids=[],
            actor="human",
            channel="cli",
            reason="reviewed every oracle point",
        )

    def _register_run(self, run_id, state):
        run_dir = self.root / "runs" / run_id
        run_dir.mkdir(parents=True)
        record = append(
            run_dir / "events.jsonl", "RUN_CREATED", {"x": 1},
            idempotency_key=f"k-{run_id}", run_id=run_id,
        )
        append(
            run_dir / "events.jsonl", "RUN_STATE_CHANGED", {"to": state},
            idempotency_key=f"s-{run_id}", run_id=run_id,
        )
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": run_id, "run_state": state,
            "workspace_type": "Document", "strategy": "race",
        }))
        register_run(
            self.root / "runs", run_id=run_id, create_key=f"ck-{run_id}",
            initial_event_hash=record.event["sha256"], controlled_path=run_id,
        )


class CohortSeparationTests(_Base):
    def setUp(self):
        super().setUp()
        # production: found P-1 only
        self._confirm(run_id="run-prod", candidate="claude", point="P-1")
        self._complete(
            cohort="production", run_id="run-prod", candidate="claude", confirmed=["P-1"],
        )
        # controlled: found both
        self._confirm(track="t1", trial="T1", run_id="run-ctrl", candidate="codex", point="P-1")
        self._confirm(track="t1", trial="T1", run_id="run-ctrl", candidate="codex", point="P-2")
        self._complete(
            cohort="track", track="t1", trial="T1", run_id="run-ctrl",
            candidate="codex", confirmed=["P-1", "P-2"],
        )

    def test_the_two_cohorts_report_different_numbers(self):
        production = evaluate(self.root, oracle_points=ORACLE, cohort="production")
        controlled = evaluate(self.root, oracle_points=ORACLE, cohort="track")

        self.assertEqual(production["tp"], 1)
        self.assertAlmostEqual(production["recall"], 0.5)
        self.assertEqual(controlled["tp"], 2)
        self.assertAlmostEqual(controlled["recall"], 1.0)
        self.assertNotEqual(
            (production["tp"], production["fn"]),
            (controlled["tp"], controlled["fn"]),
            "the cohort parameter only relabelled the output",
        )

    def test_the_cohorts_do_not_overlap(self):
        production = evaluate(self.root, oracle_points=ORACLE, cohort="production")
        controlled = evaluate(self.root, oracle_points=ORACLE, cohort="track")

        prod_units = {(u["track_ref"], u["trial"]) for u in production["units"]}
        ctrl_units = {(u["track_ref"], u["trial"]) for u in controlled["units"]}
        self.assertEqual(prod_units & ctrl_units, set(), "a unit appeared in both cohorts")
        self.assertEqual(production["units_total"], 1)
        self.assertEqual(controlled["units_total"], 1)

    def test_scope_restricts_to_the_authorized_data(self):
        scoped = evaluate(
            self.root, oracle_points=ORACLE, cohort="track", scope=["T1"],
        )
        self.assertEqual(scoped["tp"], 2)
        self.assertEqual(scoped["scope"], ["T1"])

        # A scope that authorizes nothing returns nothing — it never falls back
        # to "show everything".
        empty = evaluate(
            self.root, oracle_points=ORACLE, cohort="track", scope=["not-authorized"],
        )
        self.assertEqual(empty["tp"], 0)
        self.assertEqual(empty["units_total"], 0)

    def test_a_trial_linked_to_a_run_is_still_controlled(self):
        """A controlled trial executes in a run; that must not make it production."""
        production = evaluate(self.root, oracle_points=ORACLE, cohort="production")
        self.assertEqual(
            production["units_total"], 1,
            "the controlled trial leaked into the production cohort",
        )


class UnattributedTests(_Base):
    def test_a_mapping_with_neither_track_nor_run_is_unknown(self):
        self._confirm(run_id="", candidate="claude", point="P-1")

        production = evaluate(self.root, oracle_points=ORACLE, cohort="production")
        controlled = evaluate(self.root, oracle_points=ORACLE, cohort="track")

        self.assertEqual(production["tp"], 0, "an unattributable record was counted as production")
        self.assertEqual(controlled["tp"], 0, "an unattributable record was counted as controlled")
        self.assertEqual(production["counts"]["unattributed_mappings"], 1)

    def test_an_unknown_cohort_is_refused_not_relabelled(self):
        with self.assertRaises(ValueError):
            evaluate(self.root, oracle_points=ORACLE, cohort="everything")


class CanonicalFactTests(_Base):
    def test_facts_use_the_authoritative_state_not_a_stale_manifest(self):
        """A manifest left behind by a crash must not report a run completed."""
        self._register_run("run-crashed", "FAILED")
        manifest = json.loads((self.root / "runs" / "run-crashed" / "manifest.json").read_text())
        manifest["run_state"] = "COMPLETED"  # stale/lying compatibility view
        (self.root / "runs" / "run-crashed" / "manifest.json").write_text(json.dumps(manifest))

        facts = load_catalog_facts(self.root)

        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]["state"], "FAILED")
        self.assertFalse(facts[0]["business_complete"])

    def test_an_unknown_cost_is_null_not_zero(self):
        self._register_run("run-usage", "COMPLETED")
        (self.root / "runs" / "run-usage" / "usage.jsonl").write_text(
            json.dumps({"duration_seconds": 12.5, "cost_status": "unknown",
                        "cost_actual_usd": None}) + "\n"
        )

        facts = load_catalog_facts(self.root)

        self.assertEqual(facts[0]["cost_status"], "unknown")
        self.assertIsNone(facts[0]["cost_usd"], "an unknown cost was reported as a number")
        self.assertEqual(facts[0]["duration_seconds"], 12.5)

    def test_a_real_actual_cost_is_summed(self):
        self._register_run("run-cost", "COMPLETED")
        (self.root / "runs" / "run-cost" / "usage.jsonl").write_text(
            json.dumps({"duration_seconds": 1.0, "cost_status": "actual",
                        "cost_actual_usd": 0.25}) + "\n"
            + json.dumps({"duration_seconds": 2.0, "cost_status": "actual",
                          "cost_actual_usd": 0.5}) + "\n"
        )

        facts = load_catalog_facts(self.root)

        self.assertEqual(facts[0]["cost_status"], "actual")
        self.assertAlmostEqual(facts[0]["cost_usd"], 0.75)
        self.assertAlmostEqual(facts[0]["duration_seconds"], 3.0)

    def test_a_partly_known_cost_is_not_reported_as_a_total(self):
        self._register_run("run-partial", "COMPLETED")
        (self.root / "runs" / "run-partial" / "usage.jsonl").write_text(
            json.dumps({"cost_status": "actual", "cost_actual_usd": 0.5}) + "\n"
            + json.dumps({"cost_status": "unknown", "cost_actual_usd": None}) + "\n"
        )

        facts = load_catalog_facts(self.root)

        self.assertEqual(facts[0]["cost_status"], "partial")
        self.assertIsNone(facts[0]["cost_usd"])

    def test_failed_runs_stay_in_the_denominator(self):
        self._register_run("run-ok", "COMPLETED")
        self._register_run("run-bad", "FAILED")

        result = evaluate(self.root, oracle_points=ORACLE, cohort="production")

        self.assertEqual(result["counts"]["runs"], 2)
        self.assertEqual(result["counts"]["runs_complete"], 1)
        self.assertEqual(result["counts"]["runs_failed"], 1)


class ProductionUnitIdentityTests(_Base):
    """Production has no trial, so the RUN is what makes an evaluation unit.

    Three defects lived here, all reproduced by execution before the fix:

    * two production runs that found the same point produced the SAME mapping
      id, so the second propose was refused with ``IdempotencyConflict`` and its
      finding could never be recorded (the same shape as R-F06, via run instead
      of candidate);
    * two runs collapsed into ONE unit (``units_total`` 1), and a completion for
      run-a was accepted while its "confirmed" point was supported only by
      run-b's mapping — a forged TP;
    * two declared completions overwrote each other in the by-unit projection,
      so ``counts.completed_evaluations`` reported one.
    """

    def test_two_runs_may_record_the_same_point_and_are_two_units(self):
        self._confirm(run_id="run-1", candidate="claude", point="P-1")
        self._confirm(run_id="run-2", candidate="claude", point="P-1")

        self.assertEqual(
            len(list_mappings(self.root)), 2,
            "the second run's identical finding was refused as a duplicate id",
        )
        result = evaluate(self.root, oracle_points=ORACLE, cohort="production")
        self.assertEqual(result["units_total"], 2, "two runs merged into one unit")
        self.assertEqual(result["tp"], 2, "two independent samples were deduplicated")

    def test_a_completion_cannot_borrow_another_runs_mapping(self):
        self._confirm(run_id="run-b", candidate="claude", point="P-1")

        with self.assertRaises(MappingError) as caught:
            self._complete(
                cohort="production", run_id="run-a", candidate="claude",
                confirmed=["P-1"],
            )
        self.assertIn("no confirmed mapping supports", str(caught.exception))

    def test_two_completions_are_two_completed_evaluations(self):
        self._confirm(run_id="run-a", candidate="claude", point="P-1")
        self._complete(cohort="production", run_id="run-a", candidate="claude",
                       confirmed=["P-1"])
        self._complete(cohort="production", run_id="run-b", candidate="claude",
                       confirmed=[])

        result = evaluate(self.root, oracle_points=ORACLE, cohort="production")

        self.assertEqual(result["units_total"], 2)
        self.assertEqual(result["counts"]["completed_evaluations"], 2)
        # Each unit is scored against its OWN oracle: run-a found 1 of 2, run-b
        # reviewed both and found none, so the two independent samples give
        # TP=1, FN=3 and recall 0.25. What matters here is that BOTH
        # completions survive in the projection instead of overwriting.
        self.assertEqual(result["fn"], 3)
        self.assertAlmostEqual(result["recall"], 0.25)

    def test_a_scoped_caller_sees_its_own_completion(self):
        self._complete(cohort="production", run_id="run-a", candidate="claude",
                       confirmed=[])

        scoped = evaluate(
            self.root, oracle_points=ORACLE, cohort="production", scope=["run-a"],
        )
        self.assertEqual(scoped["units_total"], 1)
        self.assertEqual(scoped["fn"], 2)
        self.assertEqual(scoped["recall"], 0.0)

        other = evaluate(
            self.root, oracle_points=ORACLE, cohort="production", scope=["run-b"],
        )
        self.assertEqual(other["units_total"], 0, "a scope leaked another run's evaluation")


if __name__ == "__main__":
    unittest.main()
