"""Phase R / R10-R12: persistent mappings, unified aggregation, three-arm."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.aggregation import evaluate, load_catalog_facts
from arena.benchmark.mappings import list_mappings
from arena.benchmark.mappings import (
    confirm_mapping,
    list_pending_review,
    propose_mapping,
    reject_mapping,
    supersede_mapping,
)


class R10MappingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _propose(self, **kw):
        payload = dict(
            track_ref="t1", trial="trial-1", run_id="r1",
            candidate="claude", point_id="P-1",
        )
        payload.update(kw)
        return propose_mapping(self.root, **payload)

    def _confirm(self, mapping_id):
        return confirm_mapping(
            self.root, mapping_id=mapping_id, reviewer="a",
            channel="tty", reviewed_hash="h" * 32, reason="ok",
        )

    def test_proposal_never_is_truth(self):
        # R-T31: a proposal is pending — it can never enter truth tables.
        self._propose()
        table = list_pending_review(self.root)
        self.assertEqual(len(table), 1)
        self.assertEqual(table[0]["status"], "proposed")
        evaluation = evaluate(self.root, cohort="track", oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 0)
        self.assertEqual(evaluation["pending"], 1)
        # Pending-only is an INCOMPLETE evaluation: recall/FN are N/A, never 0.
        self.assertIsNone(evaluation["recall"])
        self.assertIsNone(evaluation["fn"])

    def test_confirmation_requires_human_and_is_idempotent(self):
        mapping = self._propose()
        first = self._confirm(mapping["mapping_id"])
        second = self._confirm(mapping["mapping_id"])
        self.assertEqual(first["status"], "confirmed")
        self.assertEqual(second["mapping_id"], first["mapping_id"])
        evaluation = evaluate(self.root, cohort="track", oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 1)

    def test_tp_never_exceeds_frozen_oracle(self):
        # R-T34: confirmed mappings on points OUTSIDE the frozen oracle set
        # are not TP.
        self._propose()
        self._confirm(list_pending_review(self.root)[0]["mapping_id"])
        self._propose(trial="trial-2", run_id="r2", point_id="P-outside")
        outside = [
            m["mapping_id"] for m in list_pending_review(self.root)
            if m["point_id"] == "P-outside"
        ][0]
        self._confirm(outside)
        evaluation = evaluate(self.root, cohort="track", oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 1)
        self.assertEqual(evaluation["fp"], 1)

    def test_recall_zero_when_complete_eval_misses_all(self):
        # R-T35: complete evaluation, zero hits -> recall 0 (not N/A).
        #
        # S15/11 §1: "complete" is an EXPLICIT recorded action, so the test must
        # perform one. Inferring it from point coverage made this case
        # unreachable: with no confirmed mapping there was nothing to observe,
        # and a complete evaluation that found nothing could never report 0.
        from arena.benchmark.mappings import complete_evaluation, evaluation_key

        self._propose(point_id="P-outside")
        self._confirm(list_pending_review(self.root)[0]["mapping_id"])
        complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="track", track_id="t1", trial_id="trial-1",
                run_id="r1",  # the run whose mappings were reviewed (11 §1)
                candidate_id="claude", oracle_version=None,
            ),
            oracle_points=["P-1", "P-2"],
            reviewed_point_ids=["P-1", "P-2"],
            confirmed_point_ids=[],
            confirmed_false_claim_ids=[],
            actor="a",
            channel="tty",
            reason="reviewed both oracle points, neither is supported",
        )
        evaluation = evaluate(self.root, cohort="track", oracle_points=["P-1", "P-2"])
        self.assertEqual(evaluation["recall"], 0.0)
        self.assertEqual(evaluation["tp"], 0)
        self.assertEqual(evaluation["fn"], 2)

    def test_rejection_binds_its_own_point(self):
        # 11 §1: "拒绝某 mapping 只表示映射不成立，不自动产生 FP；确认
        # false_claim_id 才计冻结错误主张单位." A rejected mapping is an
        # adjudication that the claim does not match the point — it may be a
        # matching error, not a false claim — so it is NOT a false positive.
        # It must still be bound to its own point and stay visible.
        mapping = self._propose()
        reject_mapping(self.root, mapping_id=mapping["mapping_id"], reviewer="a", reason="wrong")
        evaluation = evaluate(self.root, cohort="track", oracle_points=["P-1"])
        self.assertEqual(evaluation["fp"], 0, "a rejected mapping was counted as a false positive")
        self.assertEqual(evaluation["tp"], 0)
        unit = evaluation["units"][0]
        self.assertEqual(unit["rejected_points"], ["P-1"], "the rejection lost its own point")
        self.assertEqual(unit["pending_points"], 0)

    def test_superseded_mapping_never_counts(self):
        mapping = self._propose()
        self._confirm(mapping["mapping_id"])
        supersede_mapping(
            self.root, mapping_id=mapping["mapping_id"], reason="v2",
            reviewer="a", channel="tty",
        )
        evaluation = evaluate(self.root, cohort="track", oracle_points=["P-1"])
        self.assertEqual(evaluation["tp"], 0)

    def test_two_trials_same_point_stay_separate(self):
        # R-T36: two trials on the same point are two mappings — never merged.
        first = self._propose()
        second = self._propose(trial="trial-2", run_id="r2")
        self.assertNotEqual(first["mapping_id"], second["mapping_id"])
        self.assertEqual(len(list_pending_review(self.root)), 2)

    def test_confirmed_mapping_leaves_pending_table(self):
        # R10 regression (reviewer Critical-1): a confirmed mapping must NEVER
        # linger in the pending-review table — the active projection collapses
        # to the latest payload per mapping_id.
        mapping = self._propose()
        self._confirm(mapping["mapping_id"])
        self.assertEqual(list_pending_review(self.root), [])
        self.assertEqual(
            [m["status"] for m in list_mappings(self.root)], ["confirmed"],
        )

    def test_superseded_leaves_confirmed_view(self):
        mapping = self._propose()
        self._confirm(mapping["mapping_id"])
        supersede_mapping(
            self.root, mapping_id=mapping["mapping_id"], reason="v2",
            reviewer="a", channel="tty",
        )
        self.assertEqual(list_mappings(self.root, status="confirmed"), [])
        self.assertEqual(list_pending_review(self.root), [])


class R11AggregationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_trend_requires_all_dimensions(self):
        # R11/S17: a sample missing ANY comparison dimension (or the week) never
        # lands in a bucket; a complete sample DOES (positive control), and each
        # dimension dropped individually yields no bucket. Driven through the
        # real builder — the old test-only trend helper was removed.
        from arena.benchmark.aggregation import build_trends

        unit = {
            "candidate": "claude", "run_id": "r1", "trial": "T1",
            "attempt_id": None, "case_id": "case-a", "complete": True,
            "tp": 1, "fp": 0, "fn": 0, "pending_points": 0,
            "oracle_points": 1, "adjudicated_points": 1,
        }
        fact = {
            "run_id": "r1", "week": "2026-W49", "race_type": "Mission",
            "workspace_type": "Document", "strategy": "race",
            "rule_version": "r1", "config_fingerprint": None,
            "workers": {"claude": {"elapsed_seconds": 1.0, "tokens": 10}},
            "frozen_verdict": None, "blind_map": None,
            "cost_status": "unknown", "state": "COMPLETED", "business_complete": True,
        }
        trial = {
            "trial_id": "T1", "config_fingerprint": "cfg1", "track_version": "t1",
            "case_id": "case-a", "recorded_at": "2026-12-01T00:00:00+00:00",
        }
        families = {"case-a": "fam"}

        def build(*, unit=None, fact=None, trial=None, families=None):
            return build_trends(
                [unit or {}],
                facts_by_run={"r1": fact},
                trials={"T1": trial},
                families=families,
            )

        complete = build(unit=unit, fact=fact, trial=trial, families=families)
        self.assertEqual(len(complete["buckets"]), 1)
        self.assertEqual(complete["buckets"][0]["sample_size"], 1)

        cases = {
            # These DECIDE comparability: without one there is no bucket at all.
            "config_fingerprint": dict(
                trial={**trial, "config_fingerprint": None},
                fact={**fact, "workers": {"claude": {}}},
                blocking=True,
            ),
            "task_family": dict(families={}, blocking=True),
            "race_type": dict(fact={**fact, "race_type": None}, blocking=True),
            "workspace_type": dict(fact={**fact, "workspace_type": None}, blocking=True),
            "strategy": dict(fact={**fact, "strategy": None}, blocking=True),
            "week": dict(
                fact={**fact, "week": None},
                trial={**trial, "recorded_at": "not-a-timestamp"},
                blocking=True,
            ),
            # These are provenance a whole population can lack: the bucket
            # exists, keyed as an explicit unknown, and says so.
            "rule_version": dict(fact={**fact, "rule_version": None}),
            "track_version": dict(trial={**trial, "track_version": None}),
        }
        for dimension, overrides in cases.items():
            result = build(
                unit=unit,
                fact=overrides.get("fact", fact),
                trial=overrides.get("trial", trial),
                families=overrides.get("families", families),
            )
            if overrides.get("blocking"):
                self.assertEqual(
                    result["buckets"], [],
                    f"bucket formed without {dimension}",
                )
                self.assertTrue(
                    any(dimension in line for line in result["limitations"]),
                    f"missing {dimension} was not reported: {result['limitations']}",
                )
            else:
                self.assertEqual(len(result["buckets"]), 1, dimension)
                self.assertIn(dimension, result["buckets"][0]["unknown_dimensions"])
                self.assertTrue(
                    any(dimension in note for note in result["buckets"][0]["notes"]),
                    result["buckets"][0]["notes"],
                )

    def test_oracle_required_for_recall(self):
        # Without the frozen oracle set recall is honestly N/A — never 0.
        evaluation = evaluate(self.root)
        self.assertIsNone(evaluation["recall"])


    def test_cli_history_out_writes_report(self):
        # R11: arena history --out writes the report (never silently ignored).
        import subprocess
        import sys

        proc = subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[3] / "scripts" / "arena.py"),
             "history", "--cohort", "production", "--root", str(self.tmp.name), "--out", str(Path(self.tmp.name) / "report.json")],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[3],
            env={"PYTHONPATH": "scripts", "PATH": "/usr/bin:/bin"},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads((Path(self.tmp.name) / "report.json").read_text())
        self.assertEqual(payload["cohort"], "production")


class R12ThreeArmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_comparison_runs_three_arms_when_v1_missing(self):
        # The harness degrades arm B honestly (BLOCKED_EXTERNAL) while
        # A and C still produce real observations.
        from arena.benchmark.comparison import run_three_arms

        root = Path(self.tmp.name) / "root"
        root.mkdir()
        (root / "task.md").write_text("# Task\nDo X.\n")
        source = root / "source"
        source.mkdir()
        (source / "x.md").write_text("x")
        arms = run_three_arms(
            root, task=root / "task.md", source=source,
            v1_root=Path(self.tmp.name) / "nonexistent",
        )
        self.assertEqual(sorted(arms), ["direct", "v1", "v3"])
        self.assertEqual(arms["v1"]["state"], "BLOCKED_EXTERNAL")
        self.assertIn("state", arms["direct"])
        self.assertIn("state", arms["v3"])

    def test_v1_arm_never_runs_v3_cli_from_repo_root(self):
        # R12 C1 regression: with v1_root=None and ARENA_V1_BASELINE unset,
        # Path("") must never become "." (which would execute the V3 CLI and
        # label it as V1). The arm must be BLOCKED_EXTERNAL.
        from arena.benchmark.comparison import run_three_arms

        root = Path(self.tmp.name) / "root2"
        root.mkdir()
        (root / "task.md").write_text("# Task\nDo X.\n")
        source = root / "source"
        source.mkdir()
        (source / "x.md").write_text("x")
        saved_env = os.environ.pop("ARENA_V1_BASELINE", None)
        saved_cwd = os.getcwd()
        repo_root = Path(__file__).resolve().parents[3]
        try:
            os.chdir(repo_root)  # Path("") would resolve to the V3 repo here
            arms = run_three_arms(root, task=root / "task.md", source=source)
        finally:
            os.chdir(saved_cwd)
            if saved_env is not None:
                os.environ["ARENA_V1_BASELINE"] = saved_env
        self.assertEqual(arms["v1"]["state"], "BLOCKED_EXTERNAL", arms["v1"])
        self.assertNotIn("v1_sha", arms["v1"])
        self.assertIn("V1 worktree", arms["v1"]["reason"])

    def test_v1_root_pointing_at_this_repo_is_refused(self):
        # R12 C1b: an env var pointing back at the V3 repo must not run V3 as V1.
        from arena.benchmark.comparison import run_three_arms

        root = Path(self.tmp.name) / "root3"
        root.mkdir()
        (root / "task.md").write_text("# Task\nDo X.\n")
        source = root / "source"
        source.mkdir()
        (source / "x.md").write_text("x")
        arms = run_three_arms(
            root, task=root / "task.md", source=source,
            v1_root=Path(__file__).resolve().parents[3],
        )
        self.assertEqual(arms["v1"]["state"], "BLOCKED_EXTERNAL", arms["v1"])

    def test_v1_arm_blocked_without_worktree(self):
        # R-T38: without ARENA_V1_BASELINE the V1 arm is a structured BLOCKED,
        # never a fabricated number — and never an unconditional skip.
        env = dict(os.environ)
        env.pop("ARENA_V1_BASELINE", None)
        proc = subprocess.run(
            [sys.executable, "-m", "unittest", "-v",
             "tests.e2e.test_phase_d_acceptance.PhaseDAcceptanceTests."
             "test_three_arm_comparison_with_v1_when_available"],
            capture_output=True, text=True, cwd=Path(__file__).resolve().parents[3],
            env={**env, "PYTHONPATH": "scripts"},
        )
        output = proc.stdout + proc.stderr
        self.assertIn("BLOCKED: ARENA_V1_BASELINE worktree not provided", output)


if __name__ == "__main__":
    unittest.main()
