"""Phase R / R08 real intelligent review (R-T26-R-T29 + production wiring).

RED first: the Deep chain's challenge / correction / arbitration stages were
deterministic scaffolds — challenges were two numbered placeholders, the
correction ALWAYS had new_refs=[] (so it could never revise), arbitration was
ALWAYS unresolved, and the runner never wired a judge evaluator into the chain
(production Deep was permanently INCOMPLETE). These tests fail against that
code and pass only with real evaluator-backed stages that stay honest when no
adapter is configured (never fabricated challenges/corrections/verdicts).
"""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from arena.review.deep import run_deep_review

POSITIONS = ["The ledger total is 165.00.", "Revenue recognition is premature."]


def _seed_run(root: Path, *, cited_refs=("A1",)) -> Path:
    run_dir = root / "run"
    (run_dir / "workers" / "claude").mkdir(parents=True)
    (run_dir / "evidence").mkdir(parents=True)
    (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
        "A1": {"file_id": "f1", "locator": "p1"},
        "A2": {"file_id": "f1", "locator": "p2"},
    }))
    (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
        "files": [{"file_id": "f1", "parse_status": "ok"}],
        "checks": [{"check_id": "c1", "anchor_id": "A1", "status": "pass", "layer": "L1"}],
        "extractor_version": "1.0",
    }))
    (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
        "summary": "ok",
        "findings": [
            {"finding_id": "F-1", "statement": POSITIONS[0],
             "evidence_refs": [{"anchor_id": ref} for ref in cited_refs]},
            {"finding_id": "F-2", "statement": POSITIONS[1],
             "evidence_refs": [{"anchor_id": ref} for ref in cited_refs]},
        ],
    }))
    (run_dir / "task.md").write_text("# task\n")
    (run_dir / "manifest.json").write_text(json.dumps({"run_id": "run", "config": {}}))
    return run_dir


class RoleAwareEvaluator:
    """Protocol-level fake: one object serving every real role (judge, both
    challengers, correction, chief) — exactly what the production HTTP
    evaluator exposes. Records every call for assertion."""

    supports_challenges = True
    supports_correction = True
    supports_chief = True

    def __init__(self, *, challenges=None, correction=None, chief=None, judge_minority=False):
        self.calls = []
        self.challenges = challenges or []
        self.correction = correction or {"action": "none"}
        self.chief = chief or {}
        self.judge_minority = judge_minority
        self._judge_index = 0

    def __call__(self, *, role=None, kind="judge", **kw):
        self.calls.append((kind, role, kw))
        if kind == "judge":
            self._judge_index += 1
            if self.judge_minority and self._judge_index == 4:
                return {"scores": {"accuracy": 9.0}, "score_source": "model",
                        "evidence_refs": ["A2"], "rationale": "A2 shows the total is right"}
            return {"scores": {"accuracy": 2.0}, "score_source": "model",
                    "evidence_refs": [], "rationale": "looks wrong"}
        if kind == "challenger":
            return {"challenges": self.challenges}
        if kind == "correction":
            return dict(self.correction)
        if kind == "chief":
            return {"resolutions": self.chief.get("resolutions", [])}
        raise AssertionError(f"unexpected kind {kind}")


class R08RealReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.run_dir = _seed_run(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def _disputes(self):
        return json.loads(json.dumps(self.last_report.disputes))

    def _arbitrations(self):
        out = {}
        for path in sorted((self.run_dir / "review" / "arbitration").glob("*.json")):
            out[path.name] = json.loads(path.read_text())
        return out

    def test_two_challengers_each_make_one_independent_batch_request(self):
        # R-T27: two INDEPENDENT challengers, each ONE batch over Top-K, each
        # with claim / counter-evidence refs / reason / suggestion; neither
        # sees the other's opinion; refs are verified against frozen anchors.
        evaluator = RoleAwareEvaluator(challenges=[{
            "claim": POSITIONS[0], "counter_evidence_refs": ["A1", "GHOST"],
            "reason": "A1 shows 150.00", "suggestion": "lower the total",
            "unresolved_reason": None,
        }, {
            "claim": POSITIONS[1], "counter_evidence_refs": ["A2"],
            "reason": "A2 shows the period is closed", "suggestion": "withdraw",
            "unresolved_reason": None,
        }])
        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertTrue(report.completed, report.reason)
        challenger_calls = [c for c in evaluator.calls if c[0] == "challenger"]
        self.assertEqual(len(challenger_calls), 2, "one batch per challenger, not per dispute")
        self.assertEqual({c[2]["challenger_id"] for c in challenger_calls}, {"challenger-1", "challenger-2"})
        for _, _, kw in challenger_calls:
            self.assertEqual(sorted(kw["positions"]), sorted(POSITIONS), "batch covers Top-K")
            self.assertNotIn("challenges", kw, "a challenger never sees the other's opinion")
            self.assertEqual(kw["candidate_hash"], report.baseline["candidate_hash"])
        self.assertEqual(
            sorted(d["positions"][0] for d in report.disputes), sorted(POSITIONS), "Top-K covers both positions"
        )
        by_position = {d["positions"][0]: d for d in report.disputes}
        first_dispute, second_dispute = by_position[POSITIONS[0]], by_position[POSITIONS[1]]
        for dispute in (first_dispute, second_dispute):
            self.assertEqual(dispute["challenge_status"], "generated")
            self.assertEqual(len(dispute["challenges"]), 2)
            self.assertEqual({c["challenger"] for c in dispute["challenges"]},
                             {"challenger-1", "challenger-2"})
        first = first_dispute["challenges"][0]
        self.assertEqual(first["counter_evidence_refs"], ["A1"], "unverifiable refs dropped")
        self.assertEqual(first["unverified_refs"], ["GHOST"])
        self.assertTrue(first["reason"] and first["suggestion"])
        self.assertEqual(second_dispute["challenges"][0]["counter_evidence_refs"], ["A2"])

    def test_no_challenger_adapter_writes_no_fake_challenges(self):
        # R-T27/R-T29: without a real challenger adapter NO challenge is
        # fabricated — the dispute says so explicitly.
        def plain_judge(*, role, candidate_hash, run_dir, baseline):
            return {"scores": {"accuracy": 5.0}, "score_source": "model"}

        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=plain_judge)
        self.assertTrue(report.completed, report.reason)
        for dispute in report.disputes:
            self.assertEqual(dispute["challenges"], [])
            self.assertEqual(dispute["challenge_status"], "not_generated")

    def test_withdrawal_needs_no_new_refs_and_binds_both_hashes(self):
        # R-T28: withdrawing an error is allowed WITHOUT new refs; the revision
        # binds old hash + new hash; the frozen dispute record is untouched.
        evaluator = RoleAwareEvaluator(correction={
            "action": "withdraw", "withdrawn_claims": [POSITIONS[1]],
            "new_claims": [], "rationale": "F-2 is unsupported",
        })
        original_hash = None
        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertTrue(report.completed, report.reason)
        self.assertIsNone(report.correction_rejected_first)
        correction = report.correction
        self.assertEqual(correction["action"], "withdraw")
        self.assertEqual(correction["withdrawn_claims"], [POSITIONS[1]])
        self.assertNotEqual(correction["old_candidate_hash"], correction["new_candidate_hash"])
        events = [json.loads(l) for l in (self.run_dir / "events.jsonl").read_text().splitlines() if l.strip()]
        kinds = [e["kind"] for e in events]
        self.assertIn("CORRECTION_RECORDED", kinds)
        judge_calls = [c for c in evaluator.calls if c[0] == "judge"]
        self.assertTrue(all(c[2]["candidate_hash"] == correction["new_candidate_hash"] for c in judge_calls),
                        "judges must score the POST-correction candidate")

    def test_new_claim_requires_a_new_valid_ref(self):
        # R-T28: a NEW substantive claim needs a NEW valid evidence ref —
        # already-cited refs (A1) and unknown refs (GHOST) are refused.
        evaluator = RoleAwareEvaluator(correction={
            "action": "revise", "withdrawn_claims": [],
            "new_claims": [
                {"statement": "The total is 150.00", "evidence_refs": ["A1"]},
                {"statement": "Ghost claim", "evidence_refs": ["GHOST"]},
                {"statement": "A2 supports a footnote", "evidence_refs": ["A2"]},
            ],
            "rationale": "add footnote",
        })
        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertTrue(report.completed, report.reason)
        correction = report.correction
        accepted = [c["statement"] for c in correction["accepted_new_claims"]]
        self.assertEqual(accepted, ["A2 supports a footnote"])
        refused = {c["statement"]: c["reason"] for c in correction["refused_new_claims"]}
        self.assertEqual(refused["The total is 150.00"], "REF_NOT_NEW")
        self.assertEqual(refused["Ghost claim"], "REF_UNKNOWN")
        self.assertIsNone(report.correction_rejected_first)

    def test_revision_without_any_new_evidence_is_refused(self):
        evaluator = RoleAwareEvaluator(correction={
            "action": "revise", "withdrawn_claims": [],
            "new_claims": [{"statement": "x", "evidence_refs": ["A1"]}],
            "rationale": "restate",
        })
        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertEqual(report.correction_rejected_first, "CORRECTION_NO_NEW_EVIDENCE")
        self.assertEqual(report.correction["action"], "none")

    def test_chief_arbitration_is_evidence_based_not_majority_vote(self):
        # R-T26: three judges say "wrong" with NO evidence; one judge says
        # "right" WITH evidence. The verdict is the chief's EVIDENCE-BACKED
        # call, never the majority — and the minority opinion is preserved.
        dispute_ids = None
        evaluator = RoleAwareEvaluator(
            judge_minority=True,
            chief={"resolutions": [{
                "dispute_id": "*", "resolution": "amended",
                "reason": "A2 shows the minority position holds",
                "evidence_refs": ["A2"], "minority_opinion": "judge: A2 shows the total is right",
            }]},
        )
        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertTrue(report.completed, report.reason)
        chief_calls = [c for c in evaluator.calls if c[0] == "chief"]
        self.assertEqual(len(chief_calls), 1, "one batch chief call, not a majority tally")
        for judge in chief_calls[0][2]["judges"]:
            self.assertNotIn("role", judge, "chief sees anonymous judges (no order/role bias)")
        arbitrations = self._arbitrations()
        self.assertEqual(len(arbitrations), len(report.disputes))
        for record in arbitrations.values():
            self.assertEqual(record["resolution"], "amended")
            self.assertEqual(record["evidence_refs"], ["A2"])
            self.assertIn("A2", record["reason"])
        for dispute in report.disputes:
            self.assertTrue(dispute["minority_opinions"], "evidence-backed minority preserved")
            self.assertIn("A2", dispute["minority_opinions"][0]["rationale"])

    def test_chief_resolution_without_verifiable_evidence_is_unresolved(self):
        evaluator = RoleAwareEvaluator(chief={"resolutions": [{
            "dispute_id": "*", "resolution": "accepted",
            "reason": "trust me", "evidence_refs": ["GHOST"],
        }]})
        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        for record in self._arbitrations().values():
            self.assertEqual(record["resolution"], "unresolved")
            self.assertIn("verifiable evidence", record["reason"])

    def test_without_chief_adapter_arbitration_stays_unresolved(self):
        def plain_judge(*, role, candidate_hash, run_dir, baseline):
            return {"scores": {"accuracy": 5.0}, "score_source": "model"}

        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=plain_judge)
        for record in self._arbitrations().values():
            self.assertEqual(record["resolution"], "unresolved")

    def test_every_real_call_is_charged_to_the_ledger(self):
        # analysis 1 + challengers 2 + correction 1 + judges 4 + chief 1 = 9
        evaluator = RoleAwareEvaluator(correction={"action": "none"})
        self.last_report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        ledger = json.loads((self.run_dir / "budget-ledger.json").read_text())
        self.assertEqual(ledger["logical_stage_calls"], 9)


class ProductionWiringTests(unittest.TestCase):
    """The runner must hand the Deep chain a REAL evaluator when the judge
    HTTP adapter is configured — and honestly nothing when it is not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.saved = {k: os.environ.get(k) for k in ("ARENA_JUDGE_ENDPOINT", "ARENA_JUDGE_KEY")}

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def test_unconfigured_http_api_resolves_to_no_evaluator_with_reason(self):
        from arena.config import default_config
        from arena.review.evaluators import resolve_judge_evaluator

        config = default_config()
        evaluator, reason = resolve_judge_evaluator(config, self.root / "run")
        self.assertIsNone(evaluator)
        self.assertTrue(reason and "http_api" in reason)

    def test_configured_loopback_http_api_resolves_to_a_real_evaluator(self):
        from arena.config import default_config
        from arena.review.evaluators import resolve_judge_evaluator

        config = default_config()
        config.http_api = {"endpoint_env": "ARENA_JUDGE_ENDPOINT", "api_key_env": "ARENA_JUDGE_KEY",
                           "provider": "openai"}
        os.environ["ARENA_JUDGE_ENDPOINT"] = "http://127.0.0.1:9/v1"
        os.environ["ARENA_JUDGE_KEY"] = "test-key"
        evaluator, reason = resolve_judge_evaluator(config, self.root / "run")
        self.assertIsNone(reason)
        self.assertTrue(evaluator.supports_challenges and evaluator.supports_chief)

    def test_external_endpoint_without_authorization_is_refused(self):
        from arena.config import default_config
        from arena.review.evaluators import resolve_judge_evaluator

        config = default_config()
        config.http_api = {"endpoint_env": "ARENA_JUDGE_ENDPOINT", "api_key_env": "ARENA_JUDGE_KEY"}
        os.environ["ARENA_JUDGE_ENDPOINT"] = "https://judge.example.com/v1"
        os.environ["ARENA_JUDGE_KEY"] = "test-key"
        evaluator, reason = resolve_judge_evaluator(config, self.root / "run")
        self.assertIsNone(evaluator)
        self.assertIn("egress", reason.lower())

    def test_http_evaluator_fails_closed_on_non_json_and_bad_schema(self):
        from arena.review.evaluators import HttpJudgeEvaluator

        class FakeAdapter:
            def __init__(self, text):
                self.text = text

            def judge(self, *, messages, run_dir=None):
                class E:
                    final_message = self.text
                    usage = {}
                return E()

        good = HttpJudgeEvaluator(FakeAdapter('{"scores": {"accuracy": 7}, "evidence_refs": ["A1"], "rationale": "ok"}'))
        self.assertEqual(good(kind="judge", role="r", candidate_hash="c", run_dir=self.root, baseline={})["scores"]["accuracy"], 7)
        fenced = HttpJudgeEvaluator(FakeAdapter('```json\n{"scores": {"accuracy": 3}}\n```'))
        self.assertEqual(fenced(kind="judge", role="r", candidate_hash="c", run_dir=self.root, baseline={})["scores"]["accuracy"], 3)
        non_json = HttpJudgeEvaluator(FakeAdapter("I cannot answer in JSON"))
        outcome = non_json(kind="judge", role="r", candidate_hash="c", run_dir=self.root, baseline={})
        self.assertEqual(outcome["scores"], {}, "non-JSON answer never yields scores")
        self.assertIsNone(outcome["score_source"])
        bad_type = HttpJudgeEvaluator(FakeAdapter('{"scores": {"accuracy": "high"}}'))
        self.assertEqual(bad_type(kind="judge", role="r", candidate_hash="c", run_dir=self.root, baseline={})["scores"], {}, "non-numeric scores dropped")


class RunnerProductionChainTests(unittest.TestCase):
    """End-to-end: a Deep run hands the chain a REAL evaluator when the judge
    adapter is configured, and fails honestly when the endpoint is down."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.saved = {k: os.environ.get(k) for k in ("ARENA_JUDGE_ENDPOINT", "ARENA_JUDGE_KEY")}

    def tearDown(self):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.tmp.cleanup()

    def _config(self):
        from arena.config import AgentConfig, default_config

        config = default_config()
        config.strategy = "review"
        config.agents = {
            "claude": AgentConfig(command=str(Path("tests/fixtures/fake-cli/fake_agent.py").resolve()), enabled=True),
        }
        return config

    def test_unconfigured_run_reports_evaluator_source_none(self):
        from arena.runner import start_run, wait_run

        run_id = start_run(self.root, self.task, self.source, self._config(), review_depth="Deep")
        wait_run(self.root, run_id, timeout=60)
        deep = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())["review"]["deep"]
        self.assertFalse(deep["completed"])
        self.assertTrue(deep["evaluator_source"].startswith("none:"), deep)

    def test_configured_but_unreachable_judge_is_wired_and_fails_honestly(self):
        from arena.runner import start_run, wait_run

        config = self._config()
        config.http_api = {"endpoint_env": "ARENA_JUDGE_ENDPOINT", "api_key_env": "ARENA_JUDGE_KEY"}
        os.environ["ARENA_JUDGE_ENDPOINT"] = "http://127.0.0.1:9/v1"  # closed port: no retry
        os.environ["ARENA_JUDGE_KEY"] = "test-key"
        run_id = start_run(self.root, self.task, self.source, config, review_depth="Deep")
        wait_run(self.root, run_id, timeout=60)
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        deep = manifest["review"]["deep"]
        self.assertEqual(deep["evaluator_source"], "http_api", "the real evaluator must be wired in")
        self.assertFalse(deep["completed"], "an unreachable judge never yields a completed Deep review")
        self.assertTrue(deep["incomplete"])
        self.assertIn("adapter failed", deep["reason"])
        review_dir = self.root / "runs" / run_id / "review"
        for path in (review_dir / "baseline").glob("judge-*.json"):
            self.assertIsNone(json.loads(path.read_text()).get("scores"),
                              "no judge may carry scores from a failed adapter")


if __name__ == "__main__":
    unittest.main()
