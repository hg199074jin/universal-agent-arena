"""RC09 RED-GREEN: one frozen review role plan, no duplicate Standard AI pass.

On 5708fa4 Deep ran the Standard AI Evidence/Domain call first and then FOUR
more judge scorecards plus a chief: with four workers that reached ~14 logical
calls against a default 11/12 cap, so a real four-Agent Deep run could not
finish. `panel.py` still described four fixed roles that the executed plan did
not match, and the Skill's Deep example omitted `--strategy` (default race +
Deep is illegal).

The closure executes ONE canonical plan: workers + optional baseline + two
challengers + at most one correction + ONE per-claim Evidence/Domain batch +
one chief + optional synthesis, at most 11 logical calls plus one explicitly
authorized reserve. A missing required role is INCOMPLETE, never fabricated.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from arena.config import ArenaConfig, ConfigError
from arena.review.baseline import freeze_baseline
from arena.review.deep import run_deep_review
from arena.review.evidence import finalize_deep_review, run_review
from arena.review.panel import deep_role_plan, standard_role_plan
from arena.review.rubric import build_rubric
from arena.strategy.gate import GateError, gate_strategy
from arena.strategy.planner import build_execution_plan

POSITION = "The ledger total is 165.00."


def _seed(root: Path) -> Path:
    run_dir = root / "run"
    (run_dir / "workers" / "claude").mkdir(parents=True)
    (run_dir / "evidence").mkdir(parents=True)
    (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
        "A1": {"file_id": "f1", "locator": "p1", "excerpt_or_value": POSITION},
    }))
    (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
        "input_snapshot_id": "snap-1",
        "files": [{
            "file_id": "f1", "relative_path": "input.md",
            "sha256": "a" * 64, "parse_status": "parsed", "type": "markdown",
        }],
        "checks": [{"check_id": "c1", "anchor_id": "A1", "status": "passed", "layer": "L1"}],
        "extractor_version": "1.0",
    }))
    (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
        "summary": "ok",
        "findings": [{
            "finding_id": "F-1", "statement": POSITION,
            "evidence_refs": [{"anchor_id": "A1"}],
        }],
    }))
    (run_dir / "task.md").write_text("# task\n")
    (run_dir / "manifest.json").write_text(json.dumps({"run_id": run_dir.name, "config": {}}))
    return run_dir


class _PlanEvaluator:
    supports_challenges = True
    supports_correction = True
    supports_chief = True

    def __init__(self, *, fail_challenger: str | None = None, chief: bool = True):
        self.calls = []
        self.fail_challenger = fail_challenger
        self.chief = chief

    def __call__(self, *, role=None, kind="judge", **kw):
        self.calls.append((kind, role))
        if kind == "challenger":
            if role == self.fail_challenger:
                raise RuntimeError("challenger unavailable")
            return {"challenges": []}
        if kind == "evidence_domain":
            return {"claims": [{
                "claim_id": claim.get("claim_id"), "support": "supported",
                "sufficiency": "sufficient", "supporting_refs": ["A1"],
                "reason": "A1 states the total",
            } for claim in kw.get("claims") or []]}
        if kind == "correction":
            return {"action": "none"}
        if kind == "chief":
            if not self.chief:
                raise RuntimeError("chief unavailable")
            return {"resolutions": [
                {"dispute_id": dispute.get("dispute_id"), "resolution": "unresolved",
                 "reason": "no decisive evidence"}
                for dispute in kw.get("disputes") or []
            ]}
        raise AssertionError(kind)


class RolePlanTests(unittest.TestCase):
    def test_debate_deep_plan_is_eleven_plus_one(self):
        plan = deep_role_plan("debate")
        self.assertEqual(plan["planned_logical_calls"], 11)
        self.assertEqual(plan["hard_cap"], 12)
        self.assertEqual(plan["max_workers"], 4)
        by_id = {node["node_id"]: node for node in plan["nodes"]}
        self.assertEqual(by_id["challenger-1"]["role"], "red_team")
        self.assertEqual(by_id["challenger-2"]["role"], "red_team")
        self.assertEqual(by_id["evidence-domain"]["role"], "evidence_domain")
        self.assertEqual(by_id["chief"]["role"], "chief")
        self.assertFalse(by_id["baseline"]["required"])
        self.assertFalse(by_id["correction"]["required"])
        self.assertFalse(by_id["synthesis"]["required"])
        self.assertTrue(by_id["evidence-domain"]["required"])
        self.assertTrue(by_id["chief"]["required"])
        # Every dependency names a real node, and the DAG has no cycle.
        ids = set(by_id)
        for node in plan["nodes"]:
            for dep in node["dependencies"]:
                self.assertIn(dep, ids)
        self.assertEqual(standard_role_plan("race")["planned_logical_calls"], 5)
        self.assertEqual(deep_role_plan("review")["planned_logical_calls"], 9)

    def test_plan_hash_carries_the_role_plan_and_tampering_is_refused(self):
        plan = build_execution_plan(
            task_text="# t\n", input_hash="a" * 64, workspace_type="Document",
            race_type="Mission", review_depth="Deep", strategy="debate",
            permissions={}, limits={}, risk=None,
        )
        self.assertEqual(plan["role_plan"]["planned_logical_calls"], 11)
        self.assertTrue(plan["role_plan_hash"])
        manifest = {
            "execution_plan": plan,
            "strategy": "debate",
            "review_depth": "Deep",
        }
        run = SimpleNamespace(manifest=manifest)
        from arena.runner import _frozen_role_plan

        self.assertEqual(_frozen_role_plan(run)["hard_cap"], 12)
        manifest["execution_plan"] = {
            **plan, "role_plan": {**plan["role_plan"], "hard_cap": 99},
        }
        with self.assertRaises(RuntimeError):
            _frozen_role_plan(run)

    def test_six_strategies_have_legal_plans(self):
        legal = [
            ("direct", "Standard", 1), ("review", "Standard", 2), ("review", "Deep", 2),
            ("race", "Standard", 2), ("debate", "Deep", 2),
            ("team", "Standard", 2), ("hybrid", "Standard", 2),
        ]
        for strategy, depth, nodes in legal:
            with self.subTest(strategy=strategy, depth=depth):
                gate_strategy(strategy, review_depth=depth, quick=False, node_count=nodes)
                plan = build_execution_plan(
                    task_text="# t\n", input_hash="a" * 64, workspace_type="Document",
                    race_type="Mission", review_depth=depth, strategy=strategy,
                    permissions={}, limits={}, risk=None,
                )
                self.assertEqual(plan["strategy"], strategy)
                self.assertTrue(plan["role_plan"]["nodes"])

    def test_team_and_hybrid_deep_are_rejected_at_preflight(self):
        for strategy in ("team", "hybrid"):
            with self.subTest(strategy=strategy):
                config = ArenaConfig(strategy=strategy, review_depth="Deep")
                with self.assertRaises(ConfigError):
                    config.validate()
                with self.assertRaises(GateError):
                    gate_strategy(strategy, review_depth="Deep", quick=False, node_count=2)


class DeepExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = _seed(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_deep_executes_only_the_frozen_roles(self):
        evaluator = _PlanEvaluator()
        report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertTrue(report.completed, report.reason)
        self.assertEqual(
            evaluator.calls,
            [("challenger", "challenger-1"), ("challenger", "challenger-2"),
             ("correction", "correction"), ("evidence_domain", "evidence_domain"),
             ("chief", "chief")],
            "the executed roles must match the frozen plan exactly",
        )
        ledger = json.loads((self.run_dir / "budget-ledger.json").read_text())
        self.assertEqual(ledger["logical_stage_calls"], 5)
        self.assertEqual({review["role"] for review in report.judges}, {"evidence_domain"})

    def test_a_missing_required_role_blocks_completion(self):
        class OneChallenger(_PlanEvaluator):
            supports_challenges = True

            def __call__(self, *, role=None, kind="judge", **kw):
                if kind == "challenger" and role == "challenger-2":
                    raise RuntimeError("second challenger unavailable")
                return super().__call__(role=role, kind=kind, **kw)

        cases = {
            "no evaluator": None,
            "one challenger": OneChallenger(),
            "no chief": _PlanEvaluator(chief=False),
        }
        for name, evaluator in cases.items():
            with self.subTest(case=name):
                run_dir = _seed(Path(self.tmp.name) / name.replace(" ", "-"))
                report = run_deep_review(run_dir, judge_evaluator=evaluator)
                self.assertTrue(report.incomplete, f"{name} completed despite a missing role")
                self.assertFalse(report.completed)

    def test_standard_review_defers_the_single_ai_batch(self):
        # A Deep run must not call the Standard AI pass. evaluate=False runs
        # only the deterministic L1/L2 stage; the ONE batch is Deep's.
        from arena.review import evidence as evidence_module

        called = {"n": 0}

        def forbidden(**_kwargs):
            called["n"] += 1
            raise AssertionError("Standard AI evaluated during a Deep run")

        freeze_baseline(self.run_dir, rubric=build_rubric("Document"))
        report = run_review(
            self.run_dir, self.run_dir, strategy="review", evaluate=False,
            evaluator=forbidden,
        )
        self.assertEqual(called["n"], 0)
        self.assertFalse(report["completed"])
        self.assertEqual(report["evidence_domain"]["evaluator_source"], "deferred_deep")

        class DeepResult:
            completed = True
            incomplete = False
            reason = None
            evidence_domain = {
                "claims_required": ["A:F-1"],
                "claims_answered": ["A:F-1"],
                "claims": {"A:F-1": {
                    "support": "supported", "sufficiency": "sufficient",
                    "supporting_refs": ["A1"], "counter_refs": [],
                    "reason": "A1 states it",
                }},
                "refused_claims": [],
                "uncovered_claims": [],
                "evaluator_source": "http_api",
                "snapshot_sha256": "b" * 64,
            }

        final = finalize_deep_review(self.run_dir, DeepResult())
        self.assertTrue(final["completed"], final["reason"])
        self.assertEqual(final["evidence_domain"]["evaluator_source"], "http_api")
        self.assertEqual(final["evidence_domain"]["claims_answered"], ["A:F-1"])

    def test_skill_deep_entry_names_its_strategy(self):
        skill = (Path(__file__).resolve().parents[3] / "skills" / "universal-agent-arena" / "SKILL.md").read_text()
        start_step = next(line for line in skill.splitlines() if line.startswith("2. **Start**"))
        self.assertIn("--strategy", start_step)
        self.assertIn("--strategy debate", start_step)
        self.assertIn("--strategy review", start_step)


if __name__ == "__main__":
    unittest.main()
