"""V7 / S18-S19: the three-arm comparison against the REAL V1 baseline.

These tests execute the harness for real: arm B runs the frozen V1 CLI
(``start``/``wait``/``freeze``/``reveal``) from a detached worktree of the pinned
full SHA, arm A/C run the V3 product in their own roots, every arm freezes a
synthetic verdict, and the report's numbers come from the oracle adjudication
recorded as mappings — so they can be recomputed.

They are skipped (never passed) when git or the pinned commit is unavailable:
an absent baseline is a BLOCKED_EXTERNAL environment, not a passing test.
"""
import json
import subprocess
import os
import sys
import tempfile
import unittest
from pathlib import Path

from arena.benchmark import comparison
from arena.benchmark.aggregation import evaluate

REPO_ROOT = Path(__file__).resolve().parents[2]
V1_SHA = comparison.V1_BASELINE_SHA

P1 = "客户在 2025-11 重复支付 5000 元"
P2 = "凭证号 P-001 对应的付款被记录两次"
FALSE = "供应商当期余额为零"
FALSE2 = "该合同已经由双方签署生效"


def _v1_available() -> bool:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "cat-file", "-t", V1_SHA],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    return proc.returncode == 0 and proc.stdout.strip() == "commit"


class ComparisonHarness(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.base = Path(self.tmp.name)
        self.source = self.base / "input"
        self.source.mkdir()
        (self.source / "input.md").write_text(
            "客户在 2025-11 重复支付 5000 元，凭证号 P-001。\n", encoding="utf-8", newline="\n")
        self.worktree = self.base / "v1"

    def tearDown(self):
        subprocess.run(
            ["git", "-C", str(REPO_ROOT), "worktree", "remove", "--force", str(self.worktree)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        subprocess.run(
            ["git", "-C", str(REPO_ROOT), "worktree", "prune"], capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.tmp.cleanup()

    def _spec(self, *, arms=None, **overrides) -> dict:
        data = {
            "comparison_id": "it-3arm",
            "task": {"text": "阅读 input.md 并产出审计发现。"},
            "source": str(self.source),
            "workspace_type": "Document",
            "case": {"case_id": "case-a", "version": "1.0", "oracle_version": "v1"},
            "oracle": [
                {"point_id": "P-1", "claim": P1},
                {"point_id": "P-2", "claim": P2},
            ],
            "false_claims": [
                {"claim_id": "FC-1", "statement": FALSE},
                {"claim_id": "FC-2", "statement": FALSE2},
            ],
            "arms": arms or [
                {"name": "A", "kind": "v3-direct", "strategy": "direct", "workers": ["claude"],
                 "statements": {"claude": [P1, P2]}},
                {"name": "B", "kind": "v1", "workers": ["claude"],
                 "statements": {"claude": [P1, P2]}},
                {"name": "C", "kind": "v3-hybrid", "strategy": "hybrid",
                 "workers": ["claude", "codex"],
                 "statements": {"claude": [P1], "codex": [FALSE, FALSE2]}},
            ],
            "repeats": 1,
            "synthetic": True,
            "v1_sha": V1_SHA,
        }
        data.update(overrides)
        return data


@unittest.skipIf(
    os.name == "nt",
    "arm B runs the pinned V1 CLI, whose POSIX-only launcher cannot execute on "
    "Windows; the frozen baseline must not be patched to make this test pass",
)
class RealThreeArmTests(ComparisonHarness):
    @unittest.skipUnless(_v1_available(), "frozen V1 commit is not in this clone")
    def test_three_arms_freeze_and_report_a_real_degradation(self):
        spec = comparison.spec_from_dict(self._spec(), base_dir=self.base)
        report = comparison.run_comparison(
            spec, base_root=self.base / "run", v1_worktree=self.worktree,
        )

        self.assertEqual(report["summary"]["frozen"], 3)
        self.assertEqual(report["summary"]["blocked"], 0)
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(report["v1"]["head"], V1_SHA)
        self.assertTrue(report["v1"]["clean"])
        self.assertTrue(report["synthetic"])

        # Arm B really is the V1 baseline: its runner id is the V1 CLI's own run,
        # and the normalizer read the frozen V1 artifacts.
        arm_b = report["arms"]["B-r1"]
        self.assertEqual(arm_b["kind"], "v1")
        self.assertTrue(arm_b["frozen"])
        # The run was executed by the V1 runner, not the V3 one: V1's public
        # status carries "judge_packet", V3's carries "judge_packet_ready".
        status = json.loads(
            (Path(arm_b["root"]) / "runs" / arm_b["run_id"] / "public-status.json").read_text()
        )
        self.assertIn("judge_packet", status)
        self.assertNotIn("judge_packet_ready", status)
        self.assertEqual(arm_b["normalized"]["normalizer_version"], "2")
        self.assertEqual(arm_b["evaluation"]["tp"], 2)
        self.assertAlmostEqual(arm_b["evaluation"]["recall"], 1.0)

        arm_a = report["arms"]["A-r1"]
        self.assertEqual(arm_a["evaluation"]["tp"], 2)
        self.assertAlmostEqual(arm_a["evaluation"]["recall"], 1.0)

        # The deliberately degraded hybrid arm. Its WORKER RAW layer holds one
        # point and two false claims; the synthetic scorecard (finding count)
        # then deterministically selects the worker carrying the false claims,
        # regardless of slot tie-breaking, so the FINAL delivered layer is
        # scored separately and honestly reports TP0/FP2 — the raw and final
        # layers are never mixed.
        arm_c = report["arms"]["C-r1"]
        self.assertEqual(arm_c["evaluation"]["tp"], 0)
        self.assertEqual(arm_c["evaluation"]["fp"], 2)
        self.assertEqual(arm_c["evaluation"]["fn"], 2)  # one delivered unit
        self.assertAlmostEqual(arm_c["evaluation"]["precision"], 0.0)
        self.assertAlmostEqual(arm_c["evaluation"]["recall"], 0.0)
        raw = arm_c["worker_raw_provisional"]["candidates"]
        self.assertEqual((raw["claude"]["tp"], raw["claude"]["fp"]), (1, 0))
        self.assertEqual((raw["codex"]["tp"], raw["codex"]["fp"]), (0, 2))
        self.assertEqual(
            arm_c["layers"]["final_delivery"]["source"],
            "frozen_verdict_result_compat",
        )
        self.assertFalse(arm_c["layers"]["final_delivery"]["is_delivery"])
        self.assertIn("C-r1", report["summary"]["degradation"])

        # Each arm keeps its own root and artifacts.
        roots = {record["root"] for record in report["arms"].values()}
        self.assertEqual(len(roots), 3)
        self.assertTrue(all(Path(root).is_dir() for root in roots))
        self.assertTrue(Path(report["artifact"]).is_file())

    @unittest.skipUnless(_v1_available(), "frozen V1 commit is not in this clone")
    def test_the_documented_recompute_command_reproduces_the_arm_numbers(self):
        spec = comparison.spec_from_dict(self._spec(), base_dir=self.base)
        report = comparison.run_comparison(
            spec, base_root=self.base / "run", v1_worktree=self.worktree,
        )
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "arena.py"), "history",
             "--cohort", "track", "--root", report["scoring_root"],
             "--oracle-points", ",".join(spec.oracle_points)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=REPO_ROOT,
            env={"PYTHONPATH": str(REPO_ROOT / "scripts"), "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", ""))},
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        recomputed = json.loads(proc.stdout)
        per_trial = {}
        for unit in recomputed["units"]:
            row = per_trial.setdefault(unit["trial"], {"tp": 0, "fp": 0, "fn": 0})
            row["tp"] += unit["tp"]
            row["fp"] += unit["fp"]
            row["fn"] += unit["fn"] or 0
        for trial, expected in per_trial.items():
            arm = report["arms"][trial]["evaluation"]
            self.assertEqual((expected["tp"], expected["fp"], expected["fn"]),
                             (arm["tp"], arm["fp"], arm["fn"]), trial)

    @unittest.skipUnless(_v1_available(), "frozen V1 commit is not in this clone")
    def test_repeated_trials_are_separate_rows(self):
        spec = comparison.spec_from_dict(self._spec(repeats=2), base_dir=self.base)
        report = comparison.run_comparison(
            spec, base_root=self.base / "run2", v1_worktree=self.worktree,
        )
        self.assertEqual(sorted(report["arms"]), ["A-r1", "A-r2", "B-r1", "B-r2", "C-r1", "C-r2"])
        self.assertEqual(report["summary"]["frozen"], 6)


class BlockedEnvironmentTests(ComparisonHarness):
    def test_a_missing_v1_baseline_is_blocked_not_faked(self):
        spec = comparison.spec_from_dict(self._spec(), base_dir=self.base)
        report = comparison.run_comparison(spec, base_root=self.base / "run")

        arm_b = report["arms"]["B-r1"]
        self.assertEqual(arm_b["state"], "BLOCKED_EXTERNAL")
        self.assertTrue(arm_b["blocked"])
        self.assertIn("no V1 root", arm_b["reason"])
        self.assertNotIn("evaluation", arm_b)
        # The V3 arms still ran and were scored.
        self.assertTrue(report["arms"]["A-r1"]["frozen"])
        self.assertEqual(report["summary"]["blocked"], 1)
        self.assertTrue(any("BLOCKED_EXTERNAL" in line for line in report["limitations"]))
        self.assertIn("git worktree add --detach", report["v1"]["reproduce"])

    def test_a_v3_checkout_is_not_accepted_as_the_v1_baseline(self):
        # The V3 worktree is the same REPOSITORY at a different HEAD: identity is
        # the full observed SHA, never the path.
        identity = comparison.v1_identity(REPO_ROOT, V1_SHA)
        self.assertFalse(identity["ok"])
        self.assertIn("not the frozen baseline", identity["reason"])
        self.assertNotEqual(identity.get("head"), V1_SHA)

    def test_an_agent_command_cannot_be_injected(self):
        # The only worker is the explicit test worker; a spec that tries to pass
        # /bin/true (or any command) is refused rather than silently accepted.
        with self.assertRaises(comparison.ComparisonError):
            comparison.spec_from_dict(
                self._spec(agent_command="/bin/true"), base_dir=self.base,
            )

    def test_real_model_mode_is_refused(self):
        with self.assertRaises(comparison.ComparisonError):
            comparison.spec_from_dict(self._spec(synthetic=False), base_dir=self.base)

    def test_unknown_spec_fields_are_refused(self):
        with self.assertRaises(comparison.ComparisonError):
            comparison.spec_from_dict(self._spec(unknown_field=1), base_dir=self.base)

    def test_an_existing_comparison_artifact_is_never_overwritten(self):
        spec = comparison.spec_from_dict(self._spec(), base_dir=self.base)
        base = self.base / "run3"
        base.mkdir()
        (base / f"comparison-{spec.comparison_id}.json").write_text("{}", encoding="utf-8", newline="\n")
        with self.assertRaises(comparison.ComparisonError):
            comparison.run_comparison(spec, base_root=base)


class NormalizerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_result(self, worker: str, statements: list[str]) -> None:
        snapshot = self.root / "workers" / worker / "snapshot"
        snapshot.mkdir(parents=True)
        (snapshot / "result.json").write_text(json.dumps({
            "schema_version": "1.0",
            "summary": "synthetic",
            "findings": [
                {
                    "finding_id": f"F-{index}",
                    "statement": statement,
                    "kind": "fact",
                    "evidence_refs": [{
                        "relative_path": "input.md", "locator": "line 1",
                        "excerpt_or_value": statement,
                    }],
                    "reasoning": "test",
                    "counter_evidence": [],
                    "limitations": [],
                    "severity": "important",
                    "confidence": 0.9,
                    "follow_up": "",
                }
                for index, statement in enumerate(statements, start=1)
            ],
            "assumptions": [], "unresolved_questions": [], "recommendations": [],
        }), encoding="utf-8", newline="\n")

    def test_whitespace_is_normalized_before_matching(self):
        self._write_result("claude", ["客户在  2025-11\n重复支付 5000 元", "完全无关的句子"])
        oracle = (comparison.OraclePoint("P-1", "客户在 2025-11 重复支付 5000 元"),)
        normalized = comparison.normalize_arm(
            self.root, oracle=oracle, false_claims=(),
        )
        self.assertEqual(normalized["claims"][0]["point_id"], "P-1")
        self.assertIsNone(normalized["claims"][1]["point_id"])
        # An unmatched claim is NOT silently a false positive.
        self.assertEqual(len(normalized["unmatched_claims"]), 1)
        self.assertIsNone(normalized["claims"][1]["false_claim_id"])

    def test_a_tampered_scorecard_is_not_normalized(self):
        judge = self.root / "judge"
        judge.mkdir()
        scorecard = judge / "scorecard.json"
        scorecard.write_text(json.dumps({"winner": "A", "scores": {"A": 10}}), encoding="utf-8", newline="\n")
        (judge / "freeze.json").write_text(
            json.dumps({"scorecard_sha256": "0" * 64}), encoding="utf-8", newline="\n")
        normalized = comparison.normalize_arm(
            self.root, oracle=(comparison.OraclePoint("P-1", "x"),), false_claims=(),
        )
        self.assertIsNone(normalized["scorecard"])


if __name__ == "__main__":
    unittest.main()
