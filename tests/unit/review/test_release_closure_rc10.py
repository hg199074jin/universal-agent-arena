"""RC10: full evaluation identity, honest oracle states, and separate layers.

The pre-RC10 defects this file pins down:

* mapping ids and aggregation units used a six-field key, so the same
  trial/candidate under a different case/oracle/rule/attempt collapsed into one
  sample and one unit's completion could be satisfied by another unit's mapping;
* ``has_oracle = bool(oracle)`` conflated "no oracle available" with "a human
  confirmed the oracle is empty", and emitted precision for partially reviewed
  evaluations;
* the three-arm harness normalized worker raw output and scored it as the final
  result, with unmatched claims dropped instead of pending.
"""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from arena.benchmark import comparison
from arena.benchmark.aggregation import evaluate, evaluate_units
from arena.benchmark.mappings import (
    MappingError,
    complete_evaluation,
    confirm_mapping,
    evaluation_key,
    list_mappings,
    propose_mapping,
)

P1 = "客户重复支付了 5000 元"
P2 = "凭证 P-001 的付款被记录了两次"
FALSE = "供应商当期余额为零"


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _mapping(self, *, point_id="P-1", false_claim_id=None, match_type="claim",
                 claim_group_ids=None, refs=None, **overrides):
        fields = {
            "track_ref": "track-a",
            "trial": "T1",
            "run_id": "run-1",
            "candidate": "claude",
            "oracle_version": "v1",
            "cohort": "track",
            "track_version": "1.0",
            "case_id": "case-a",
            "case_version": "1.0",
            "arm": "A",
            "rule_hash": "rule-1",
            "attempt_id": "att-1",
        }
        fields.update(overrides)
        mapping = propose_mapping(
            self.root,
            point_id=point_id,
            false_claim_id=false_claim_id,
            match_type=match_type,
            claim_group_ids=claim_group_ids,
            refs=refs,
            **fields,
        )
        return confirm_mapping(
            self.root,
            mapping_id=mapping["mapping_id"],
            reviewer="human",
            channel="cli",
            reviewed_hash="h" * 16,
            reason="reviewed against the frozen oracle",
        )

    def _complete(self, *, oracle_points, confirmed_points=(), confirmed_false=(),
                  expected_claims=None, reviewed_claims=None, pending_ids=None,
                  **overrides):
        fields = {
            "cohort": "track",
            "track_id": "track-a",
            "track_version": "1.0",
            "trial_id": "T1",
            "arm": "A",
            "case_id": "case-a",
            "case_version": "1.0",
            "oracle_version": "v1",
            "run_id": "run-1",
            "attempt_id": "att-1",
            "candidate_id": "claude",
            "rule_hash": "rule-1",
        }
        fields.update(overrides)
        return complete_evaluation(
            self.root,
            key=evaluation_key(**fields),
            oracle_points=list(oracle_points),
            reviewed_point_ids=list(oracle_points),
            confirmed_point_ids=list(confirmed_points),
            confirmed_false_claim_ids=list(confirmed_false),
            expected_claim_ids=expected_claims,
            reviewed_claim_ids=reviewed_claims,
            pending_ids=pending_ids,
            actor="human",
            channel="cli",
            reason="reviewed the complete unit",
        )


class FullEvaluationKeyTests(_Base):
    def test_each_version_rule_attempt_case_and_oracle_is_its_own_unit(self):
        variants = [
            {},
            {"case_version": "2.0"},
            {"oracle_version": "v2"},
            {"rule_hash": "rule-2"},
            {"attempt_id": "att-2"},
            {"track_version": "2.0"},
            {"arm": "B"},
        ]
        self._mapping()
        self._complete(oracle_points=["P-1"], confirmed_points=["P-1"])
        for index, overrides in enumerate(variants[1:], start=1):
            self._mapping(**overrides)
            self._complete(
                oracle_points=["P-1"], confirmed_points=["P-1"], **overrides,
            )

        units = evaluate_units(self.root, cohort="track", oracle_points=["P-1"])

        self.assertEqual(
            len(units), len(variants),
            "different case/version/rule/attempt/arm units were merged",
        )
        self.assertEqual({unit["tp"] for unit in units}, {1})
        self.assertEqual(len({unit["case_version"] for unit in units}), 2)
        self.assertEqual(len({unit["oracle_version"] for unit in units}), 2)
        self.assertEqual(len({unit["rule_hash"] for unit in units}), 2)
        self.assertEqual(len({unit["attempt_id"] for unit in units}), 2)

    def test_mapping_id_binds_the_whole_key_and_sorted_claim_groups(self):
        first = propose_mapping(
            self.root, track_ref="t", trial="T", run_id="r", candidate="c",
            point_id="P", oracle_version="v1", case_id="c1", case_version="1",
            arm="A", rule_hash="r1", attempt_id="a1", cohort="track",
            claim_group_ids=["b", "a"],
        )
        same = propose_mapping(
            self.root, track_ref="t", trial="T", run_id="r", candidate="c",
            point_id="P", oracle_version="v1", case_id="c1", case_version="1",
            arm="A", rule_hash="r1", attempt_id="a1", cohort="track",
            claim_group_ids=["a", "b"],
        )
        other_case = propose_mapping(
            self.root, track_ref="t", trial="T", run_id="r", candidate="c",
            point_id="P", oracle_version="v1", case_id="c1", case_version="2",
            arm="A", rule_hash="r1", attempt_id="a1", cohort="track",
            claim_group_ids=["a", "b"],
        )
        other_rule = propose_mapping(
            self.root, track_ref="t", trial="T", run_id="r", candidate="c",
            point_id="P", oracle_version="v1", case_id="c1", case_version="1",
            arm="A", rule_hash="r2", attempt_id="a1", cohort="track",
            claim_group_ids=["a", "b"],
        )
        other_groups = propose_mapping(
            self.root, track_ref="t", trial="T", run_id="r", candidate="c",
            point_id="P", oracle_version="v1", case_id="c1", case_version="1",
            arm="A", rule_hash="r1", attempt_id="a1", cohort="track",
            claim_group_ids=["a", "c"],
        )

        self.assertEqual(first["mapping_id"], same["mapping_id"])
        self.assertNotEqual(first["mapping_id"], other_case["mapping_id"])
        self.assertNotEqual(first["mapping_id"], other_rule["mapping_id"])
        self.assertNotEqual(first["mapping_id"], other_groups["mapping_id"])

    def test_completion_cannot_borrow_another_units_confirmed_mapping(self):
        self._mapping(case_version="2.0")

        with self.assertRaises(MappingError) as caught:
            self._complete(oracle_points=["P-1"], confirmed_points=["P-1"])

        self.assertIn("no confirmed mapping supports", str(caught.exception))

    def test_completion_must_reference_every_claim_it_declares_reviewed(self):
        self._mapping(refs=["claim-1"], claim_group_ids=["claim-1"])

        with self.assertRaises(MappingError) as caught:
            self._complete(
                oracle_points=["P-1"], confirmed_points=["P-1"],
                expected_claims=["claim-1", "claim-2"],
                reviewed_claims=["claim-1", "claim-2"],
            )
        self.assertIn("no mapping references", str(caught.exception))


class OracleStateTests(_Base):
    def test_confirmed_empty_oracle_is_zero_truth_not_missing(self):
        self._complete(oracle_points=[])

        result = evaluate(self.root, cohort="track", oracle_points=["O1"])

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["oracle_state"], "confirmed_empty")
        self.assertEqual(result["oracle_points"], 0)
        self.assertEqual((result["tp"], result["fp"], result["fn"]), (0, 0, 0))
        self.assertIsNone(result["recall"])
        self.assertIsNone(result["precision"])
        self.assertEqual(result["units_complete"], 1)

    def test_confirmed_empty_oracle_counts_reviewed_false_claims_as_fp(self):
        self._mapping(point_id=None, false_claim_id="FC-1", match_type="false_claim")
        self._complete(oracle_points=[], confirmed_false=["FC-1"])

        result = evaluate(self.root, cohort="track", oracle_points=["O1"])

        self.assertEqual(result["oracle_state"], "confirmed_empty")
        self.assertEqual(result["fp"], 1)
        self.assertEqual(result["precision"], 0.0)
        self.assertIsNone(result["recall"])

    def test_missing_oracle_is_not_available_and_not_zero(self):
        result = evaluate(self.root, cohort="track", oracle_points=[])

        self.assertEqual(result["status"], "no_verdicts")
        self.assertEqual(result["oracle_state"], "not_available")
        self.assertIsNone(result["precision"])
        self.assertIsNone(result["recall"])

    def test_scoped_empty_evaluation_does_not_leak_global_oracle_count(self):
        """P1: a scoped session with no authorized runs sees no global count."""
        result = evaluate(
            self.root, cohort="track", oracle_points=["O1", "O2"], scope=[],
        )

        self.assertEqual(result["oracle_points"], 0)
        self.assertEqual(result["caller_oracle_points"], 0)
        self.assertEqual(result["quality"]["coverage"]["oracle_points"], 0)
        self.assertEqual(result["oracle_state"], "not_available")
        self.assertEqual(result["units_total"], 0)

    def test_partial_coverage_has_no_formal_precision(self):
        self._mapping()

        result = evaluate(self.root, cohort="track", oracle_points=["P-1", "P-2"])

        self.assertEqual(result["status"], "incomplete")
        self.assertIsNone(result["precision"], "a partial review emitted formal precision")
        self.assertIsNone(result["recall"])
        self.assertEqual(result["reviewed_subset"]["label"], "reviewed_subset_not_formal")
        self.assertEqual(result["reviewed_subset"]["precision"], 1.0)

    def test_pending_ids_still_block_completion(self):
        with self.assertRaises(MappingError) as caught:
            self._complete(oracle_points=["P-1"], pending_ids=["claim-x"])
        self.assertIn("pending", str(caught.exception))


class _LayerBase(_Base):
    def _run_with_worker(self, run_dir: Path, claims: list[str]) -> dict:
        run_dir.mkdir(parents=True)
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": run_dir.name,
            "state": "COMPLETED",
            "workers": {"claude": {"current_attempt_id": "att-1"}},
            "blind_state": "REVEALED",
        }))
        (run_dir / "blind-map.json").write_text(json.dumps({"A": "claude"}))
        worker = run_dir / "workers" / "claude"
        worker.mkdir(parents=True)
        (worker / "result.json").write_text(json.dumps({
            "summary": "synthetic",
            "findings": [
                {
                    "finding_id": f"F-{index}",
                    "statement": statement,
                    "kind": "fact",
                    "evidence_refs": [{"relative_path": "input.md", "locator": "line 1",
                                       "excerpt_or_value": statement}],
                }
                for index, statement in enumerate(claims, start=1)
            ],
        }))
        return {"run_dir": run_dir}

    def _scorecard(self, run_dir: Path, *, winner: str = "A") -> None:
        import hashlib

        judge = run_dir / "judge"
        judge.mkdir(parents=True)
        path = judge / "scorecard.json"
        path.write_text(json.dumps({"winner": winner, "scores": {winner: 1}}))
        (judge / "freeze.json").write_text(json.dumps({
            "scorecard_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }))

    def _ready_delivery(self, run_dir: Path, statements: list[str]) -> None:
        from arena.delivery.version import (
            RunContext, create_delivery_version, mark_delivery_ready,
        )

        context = RunContext(run_dir)
        create_delivery_version(context, delivery_id="final")
        artifact_dir = run_dir / "deliveries" / "final"
        artifact_dir.mkdir(parents=True)
        document = {
            "body_claims": [
                {
                    "claim_id": f"delivered-{index}",
                    "public_slot": "A",
                    "statement": statement,
                    "evidence_refs": [],
                }
                for index, statement in enumerate(statements, start=1)
            ]
        }
        json_path = artifact_dir / "v1.json"
        md_path = artifact_dir / "v1.md"
        json_path.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")
        md_path.write_text("# delivered\n", encoding="utf-8")
        mark_delivery_ready(
            context,
            delivery_id="final",
            version=1,
            artifact_hashes={
                "json_file_sha256": comparison._file_sha256(json_path),
                "md_file_sha256": comparison._file_sha256(md_path),
            },
            validation={"valid": True},
        )

    def _spec(self, *, synthetic: bool = True):
        source = self.root / "input"
        source.mkdir(exist_ok=True)
        (source / "input.md").write_text("\n".join([P1, P2, FALSE]), encoding="utf-8")
        return comparison.spec_from_dict({
            "comparison_id": "cmp-rc10",
            "task": {"text": "read the input"},
            "source": str(source),
            "workspace_type": "Document",
            "case": {"case_id": "case-a", "version": "1.0", "oracle_version": "v1"},
            "oracle": [
                {"point_id": "P-1", "claim": P1},
                {"point_id": "P-2", "claim": P2},
            ],
            "false_claims": [{"claim_id": "FC-1", "statement": FALSE}],
            "arms": [{
                "name": "A", "kind": "v3-direct", "workers": ["claude"],
                "statements": {"claude": [P1]},
            }],
            "synthetic": synthetic,
            "v1_sha": comparison.V1_BASELINE_SHA,
        }, base_dir=self.root, allow_real=not synthetic)

    def _score(self, run_dir: Path, spec):
        normalized = comparison.normalize_arm(
            run_dir, oracle=spec.oracle, false_claims=spec.false_claims,
        )
        scoring_root = self.root / "scoring"
        scoring_root.mkdir()
        result = comparison._score_arm(
            scoring_root, spec, arm_name="A", trial_id="A-r1",
            run_id=run_dir.name, normalized=normalized,
        )
        return normalized, result, scoring_root


class MultiClaimTests(_Base):
    def test_multiple_claims_for_one_point_keep_one_tp_and_all_evidence(self):
        mapping = propose_mapping(
            self.root, track_ref="t1", trial="T1", run_id="r1",
            candidate="claude", point_id="P-1", oracle_version="v1",
            cohort="track", claim_group_ids=["b", "a"], refs=["b", "a"],
        )
        confirm_mapping(
            self.root, mapping_id=mapping["mapping_id"], reviewer="human",
            channel="cli", reviewed_hash="h" * 16, reason="same point, two claims",
        )
        complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="track", track_id="t1", trial_id="T1", run_id="r1",
                candidate_id="claude", oracle_version="v1",
            ),
            oracle_points=["P-1"], reviewed_point_ids=["P-1"],
            confirmed_point_ids=["P-1"], confirmed_false_claim_ids=[],
            expected_claim_ids=["a", "b"], reviewed_claim_ids=["a", "b"],
            actor="human", channel="cli", reason="reviewed both claims",
        )

        result = evaluate(self.root, cohort="track", oracle_points=["P-1"])
        row = next(item for item in list_mappings(self.root) if item["point_id"] == "P-1")

        self.assertEqual(result["tp"], 1, "two claims for one point inflated TP")
        self.assertEqual(result["fn"], 0)
        self.assertEqual(row["claim_group_ids"], ["a", "b"], "evidence groups were lost")


class LayerSeparationTests(_LayerBase):
    def test_raw_fp_is_not_the_final_result_and_real_delivery_wins(self):
        run_dir = self.root / "run-delivery"
        self._run_with_worker(run_dir, [P1, FALSE])  # raw TP1/FP1
        self._ready_delivery(run_dir, [P1, P2])      # corrected final TP2/FP0
        spec = self._spec()

        normalized, scored, scoring_root = self._score(run_dir, spec)

        final = normalized["layers"]["final_delivery"]
        self.assertEqual(final["source"], "delivery_version")
        self.assertTrue(final["is_delivery"])
        self.assertEqual(
            {claim["review_status"] for claim in final["claims"]},
            {"mapped"},
        )
        raw = comparison._provisional_layer(normalized["layers"]["worker_raw"], spec)
        self.assertEqual((raw["candidates"]["claude"]["tp"], raw["candidates"]["claude"]["fp"]), (1, 1))
        self.assertEqual(scored["status"], "scored")

        evaluation = evaluate(
            scoring_root, cohort="track", oracle_points=spec.oracle_points,
            scope=[spec.comparison_id],
        )
        self.assertEqual((evaluation["tp"], evaluation["fp"], evaluation["fn"]), (2, 0, 0))
        self.assertEqual(evaluation["precision"], 1.0)
        self.assertEqual(evaluation["recall"], 1.0)

    def test_an_explicitly_empty_final_delivery_is_a_real_zero_finding_unit(self):
        run_dir = self.root / "run-empty-final"
        self._run_with_worker(run_dir, [P1])
        self._ready_delivery(run_dir, [])
        self._scorecard(run_dir)
        spec = self._spec()

        normalized, scored, scoring_root = self._score(run_dir, spec)

        self.assertEqual(normalized["layers"]["final_delivery"]["claim_count"], 0)
        self.assertEqual(scored["status"], "scored")
        evaluation = evaluate(
            scoring_root, cohort="track", oracle_points=spec.oracle_points,
            scope=[spec.comparison_id],
        )
        self.assertEqual((evaluation["tp"], evaluation["fn"]), (0, 2))
        self.assertEqual(evaluation["recall"], 0.0)
        self.assertEqual(evaluation["status"], "ok")

    def test_an_unmatched_final_claim_stays_pending_and_blocks_formal_metrics(self):
        run_dir = self.root / "run-pending"
        self._run_with_worker(run_dir, [P1])
        self._ready_delivery(run_dir, [P1, "与冻结 oracle 无关的新主张"])
        spec = self._spec()

        normalized, scored, scoring_root = self._score(run_dir, spec)

        pending = normalized["layers"]["final_delivery"]["pending_claims"]
        self.assertEqual(len(pending), 1)
        self.assertIn("无关", pending[0]["statement"])
        self.assertEqual(scored["status"], "incomplete_pending")
        self.assertEqual(len(scored["pending_claims"]), 1)

        evaluation = evaluate(
            scoring_root, cohort="track", oracle_points=spec.oracle_points,
            scope=[spec.comparison_id],
        )
        self.assertEqual(evaluation["status"], "incomplete")
        self.assertIsNone(evaluation["precision"])
        self.assertIsNone(evaluation["recall"])
        self.assertEqual(evaluation["tp"], 1)

    def test_real_frozen_runs_are_imported_never_launched(self):
        run_dir = self.root / "run-real-import"
        self._run_with_worker(run_dir, [P1, P2])
        self._ready_delivery(run_dir, [P1, P2])
        spec = self._spec(synthetic=False)

        report = comparison.import_comparison(
            spec,
            base_root=self.root / "imported",
            arms={"A": {"run_dir": str(run_dir), "identity": {"head": "x" * 40}}},
        )

        self.assertEqual(report["mode"], "imported_frozen")
        self.assertFalse(report["synthetic"])
        arm = report["arms"]["A-imported"]
        self.assertTrue(arm["imported"])
        self.assertFalse(arm["synthetic"])
        self.assertEqual(arm["layers"]["final_delivery"]["source"], "delivery_version")
        self.assertEqual((arm["evaluation"]["tp"], arm["evaluation"]["fp"]), (2, 0))
        self.assertTrue(Path(report["artifact"]).is_file())

    def test_compare_import_cli_is_the_human_entrypoint(self):
        import subprocess
        import os
        import sys

        run_dir = self.root / "run-cli-import"
        self._run_with_worker(run_dir, [P1, P2])
        self._ready_delivery(run_dir, [P1, P2])
        source = self.root / "input"
        source.mkdir(exist_ok=True)
        (source / "input.md").write_text(P1, encoding="utf-8")
        spec_data = {
            "comparison_id": "cmp-cli-import",
            "task": {"text": "read the input"},
            "source": str(source),
            "workspace_type": "Document",
            "case": {"case_id": "case-a", "version": "1.0", "oracle_version": "v1"},
            "oracle": [
                {"point_id": "P-1", "claim": P1},
                {"point_id": "P-2", "claim": P2},
            ],
            "arms": [{
                "name": "A", "kind": "v3-direct", "workers": ["claude"],
                "statements": {"claude": [P1]},
            }],
            "synthetic": False,
            "v1_sha": comparison.V1_BASELINE_SHA,
        }
        spec_path = self.root / "spec.json"
        arms_path = self.root / "arms.json"
        spec_path.write_text(json.dumps(spec_data), encoding="utf-8")
        arms_path.write_text(json.dumps({
            "A": {"run_dir": str(run_dir), "identity": {"head": "x" * 40}},
        }), encoding="utf-8")
        repo = Path(__file__).resolve().parents[3]
        proc = subprocess.run(
            [sys.executable, str(repo / "scripts" / "arena.py"), "compare", "import",
             "--spec", str(spec_path), "--arms", str(arms_path),
             "--root", str(self.root / "cli-imported"), "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=repo,
            env={"PYTHONPATH": str(repo / "scripts"), "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", ""))},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        report = json.loads(proc.stdout)
        self.assertEqual(report["mode"], "imported_frozen")
        self.assertEqual(report["arms"]["A-imported"]["evaluation"]["tp"], 2)

    def test_the_automatic_runner_refuses_a_real_spec(self):
        spec = self._spec(synthetic=False)
        with self.assertRaises(comparison.ComparisonError):
            comparison.run_comparison(spec, base_root=self.root / "never")

    def test_a_v1_import_needs_the_pinned_full_head(self):
        run_dir = self.root / "run-v1-import"
        self._run_with_worker(run_dir, [P1])
        (self.root / "input").mkdir(exist_ok=True)
        (self.root / "input" / "input.md").write_text(P1, encoding="utf-8")
        spec = comparison.spec_from_dict({
            "comparison_id": "cmp-v1-import",
            "task": {"text": "read the input"},
            "source": str(self.root / "input"),
            "workspace_type": "Document",
            "case": {"case_id": "case-a", "version": "1.0", "oracle_version": "v1"},
            "oracle": [{"point_id": "P-1", "claim": P1}],
            "arms": [{"name": "B", "kind": "v1", "workers": ["claude"],
                      "statements": {"claude": [P1]}}],
            "synthetic": False,
            "v1_sha": comparison.V1_BASELINE_SHA,
        }, base_dir=self.root, allow_real=True)

        with self.assertRaises(comparison.ComparisonError) as caught:
            comparison.import_comparison(
                spec, base_root=self.root / "imported-v1",
                arms={"B": {"run_dir": str(run_dir), "identity": {"head": "0" * 40}}},
            )
        self.assertIn("pinned full SHA", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
