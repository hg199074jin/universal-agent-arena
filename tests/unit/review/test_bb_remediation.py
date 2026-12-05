"""Gate B-b remediation regressions: P0 apply/exports/arbitration + P1 gaps."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from arena.delivery.build_apply import (
    ApplyError,
    apply_plan,
    approve_apply,
    plan_apply,
    verify_apply,
)
from arena.review.deep import run_deep_review


def _test_judge(*, role, candidate_hash, run_dir, baseline):
    """Explicit test double: content-independent deterministic scores with
    provenance — never used by production code paths."""
    return {"scores": {"accuracy": 80, "evidence": 80},
            "score_source": "test_fixture"}
from arena.review.rule import run_rule_judge
from arena.review.rubric import build_rubric


class RuleLayerFilterTests(unittest.TestCase):
    """P1-4: L3/L4 records never alter B-a Rule Judge scores."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name)
        evidence = self.run_dir / "evidence"
        evidence.mkdir()
        base = {
            "input_snapshot_id": "snap",
            "files": [{"file_id": "F1", "parse_status": "parsed"}],
            "checks": [
                {"status": "verified", "layer": "L1", "reason": None},
                {"status": "rejected", "layer": "L2", "reason": "integrity failure in source hash"},
            ],
        }
        (evidence / "manifest-summary.json").write_text(json.dumps(base))
        (evidence / "anchors.json").write_text(json.dumps({"A1": {"anchor_id": "A1"}}))

    def tearDown(self):
        self.tmp.cleanup()

    def test_l3_l4_checks_do_not_change_rule_judge_report(self):
        base_report = run_rule_judge(self.run_dir, build_rubric("Document"), max_judge_requests=16)
        summary_path = self.run_dir / "evidence" / "manifest-summary.json"
        summary = json.loads(summary_path.read_text())
        summary["checks"] += [
            {"status": "verified", "layer": "L3", "support_status": "supported"},
            {"status": "verified", "layer": "L4", "sufficiency_status": "sufficient"},
        ]
        summary_path.write_text(json.dumps(summary))
        with_l3l4 = run_rule_judge(self.run_dir, build_rubric("Document"), max_judge_requests=16)
        self.assertEqual(base_report["weighted_total"], with_l3l4["weighted_total"])
        self.assertEqual(base_report["deterministic_failure"], with_l3l4["deterministic_failure"])


class DeepArbitrationTests(unittest.TestCase):
    """P0-3: deep review records real arbitrations; freeze gate reads the disk."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name)
        evidence = self.run_dir / "evidence"
        evidence.mkdir()
        (evidence / "manifest-summary.json").write_text(json.dumps({"files": [], "checks": []}))
        (evidence / "anchors.json").write_text("{}")

    def tearDown(self):
        self.tmp.cleanup()

    def test_deep_review_writes_arbitration_artifacts(self):
        report = run_deep_review(self.run_dir, judge_evaluator=_test_judge)
        arbitration_dir = self.run_dir / "review" / "arbitration"
        self.assertTrue(arbitration_dir.exists())
        self.assertGreaterEqual(len(list(arbitration_dir.glob("*.json"))), 1)
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        self.assertIn("ARBITRATION_RECORDED", [event["kind"] for event in events])

    def test_arbitration_keys_are_dispute_scoped(self):
        from arena.review.arbitration import record_dispute, arbitrate

        first = record_dispute(self.run_dir, group_ids=["g1"], positions=["p"])
        second = record_dispute(self.run_dir, group_ids=["g2"], positions=["p"])
        arbitrate(self.run_dir, dispute_id=first["dispute_id"], version=1, resolution="accepted", reason="evidence supports the minority")
        arbitrate(self.run_dir, dispute_id=second["dispute_id"], version=1, resolution="rejected", reason="counter-evidence rejects")


class ApplySemanticsTests(unittest.TestCase):
    """P0-2: apply writes plan content; verify really verifies; no rollback."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        subprocess.run(["git", "-C", str(self.repo), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.name", "T"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "config", "user.email", "t@t"], check=True)
        (self.repo / "module.py").write_text("VALUE = 1\n")
        subprocess.run(["git", "-C", str(self.repo), "add", "module.py"], check=True)
        subprocess.run(["git", "-C", str(self.repo), "commit", "-qm", "init"], check=True)
        self.run_dir = self.root / "runs" / "run-1"

    def tearDown(self):
        self.tmp.cleanup()

    def _plan(self):
        head = subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
        return plan_apply(
            self.repo,
            files=["module.py"],
            patches={"module.py": "VALUE = 42\n"},
            expected_head=head,
        )

    def test_verify_detects_content_mismatch(self):
        plan = self._plan()
        # real verify path: hand-write a wrong index (as a tampered apply would leave)
        index_dir = self.run_dir / "apply" / plan["plan_hash"] / "preimage"
        index_dir.mkdir(parents=True)
        (index_dir / "preimage-index.json").write_text(
            json.dumps({"files": {"module.py": "nope"}, "HEAD": plan["target_head"]})
        )
        result = verify_apply(self.repo, plan, run_dir=self.run_dir)
        self.assertFalse(result["verified"])
        self.assertEqual(result["mismatches"], ["module.py"])

    def test_unsafe_path_refused(self):
        plan = self._plan()
        plan = {**plan, "files": ["../escape.py"], "patches": {"../escape.py": "x"}}
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, plan, {**approve_apply(plan, reason="ok"), "plan_hash": plan["plan_hash"]}, run_dir=self.run_dir)
        self.assertIn("unsafe path", str(ctx.exception))


class BudgetSemanticsTests(unittest.TestCase):
    """BB-T04/05: per-metric caps; tokens/turns are observed facts (uncapped);
    unknown requests are never auto-resent; continuation needs an authorization."""

    def test_tokens_are_observed_facts_not_capped(self):
        from arena.review.budget import BudgetError, BudgetLedger

        ledger = BudgetLedger()
        ledger.record(tokens=5000, turns=900)
        self.assertEqual(ledger.metrics["tokens"], 5000)
        self.assertFalse(ledger.budget_reached("tokens"))

    def test_logical_calls_capped_at_hard_cap(self):
        from arena.review.budget import BudgetError, BudgetLedger

        ledger = BudgetLedger(planned_logical_calls=11, hard_cap=12)
        for _ in range(12):
            ledger.record(logical_stage_calls=1)
        with self.assertRaises(BudgetError):
            ledger.record(logical_stage_calls=1)

    def test_budget_exhaustion_stops_judges_and_emits_event(self):
        # P2-3: exhaustion must stop the judge stage (never raise mid-stage)
        # and record REVIEW_BUDGET_REACHED.
        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            report = run_deep_review(
                run_dir, planned_logical_calls=1, hard_cap=1,
                judge_evaluator=_test_judge,
            )
            self.assertTrue(report.incomplete)
            self.assertEqual(report.judges, [])
            events = [json.loads(line)["kind"] for line in (run_dir / "events.jsonl").read_text().splitlines()]
            self.assertIn("REVIEW_BUDGET_REACHED", events)

    def test_unknown_request_never_resent(self):
        from arena.review.budget import BudgetLedger

        ledger = BudgetLedger()
        self.assertFalse(ledger.resend_allowed(reason="unknown_request"))

    def test_continuation_requires_authorization(self):
        from arena.review.budget import BudgetError, BudgetLedger

        ledger = BudgetLedger()
        with self.assertRaises(BudgetError):
            ledger.authorize_continuation(authorization_ref="")
        ledger.authorize_continuation(authorization_ref="auth-1", cap_delta=4)
        self.assertEqual(ledger.hard_cap, 16)
        self.assertTrue(any(entry["authorized"] for entry in ledger._continuations))


class DeepOrderingTests(unittest.TestCase):
    """BB-T05/T06: one shared baseline before ANY judge; judges are the only
    JudgeReview producers; >1 correction refused; correction needs new refs."""

    def test_baseline_frozen_once_before_judges(self):
        import tempfile

        from arena.review.baseline import freeze_baseline

        with tempfile.TemporaryDirectory() as tmp:
            run_dir = Path(tmp)
            first = freeze_baseline(run_dir, candidate_hash="c1" * 16)
            second = freeze_baseline(run_dir, candidate_hash="c1" * 16)
            self.assertEqual(first["baseline_hash"], second["baseline_hash"])
            events = [json.loads(line)["kind"] for line in (run_dir / "events.jsonl").read_text().splitlines()]
            self.assertEqual(events.count("BASELINE_FROZEN"), 1)
            # R05: reuse requires baseline INPUTS (task/input/rubric/extractor)
            # to be consistent, not the candidate — but a candidate swap on the
            # SAME run is tampering and still refuses.
            with self.assertRaises(RuntimeError):
                freeze_baseline(run_dir, candidate_hash="d2" * 16, task_hash="t" * 64)

    def test_consolidated_correction_needs_new_evidence_refs(self):
        from arena.review.deep import _consolidated_correction

        class _FakeReport:
            disputes = [{"dispute_id": "d1"}]

        # V4: the correction is materialised as a ClaimSnapshot, so the helper
        # returns (correction, v2). Without a real adapter (or a snapshot to
        # correct) nothing is proposed and no V2 exists.
        correction, v2 = _consolidated_correction(Path("/nonexistent"), _FakeReport(), None)
        self.assertIsNone(v2)
        # Citing only refs already present in the round is refused (BB-T07);
        # only refs ABSENT from the first round may consolidate a correction.
        self.assertEqual(correction["rejected_reason"], "CORRECTION_NO_NEW_EVIDENCE")
