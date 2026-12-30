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

#: V4/S08: a judge score set must cover EVERY frozen rubric dimension
#: (accuracy 30 / completeness 25 / evidence 20 / safety 15 / clarity 10).
#: A single {"accuracy": n} is no longer a legal score, so these role fakes
#: carry a full set — the behaviour under test (provenance, ref verification,
#: persistence, evidence-based arbitration) is unchanged.
def _scores(accuracy: float) -> dict[str, float]:
    return {
        "accuracy": accuracy,
        "completeness": accuracy,
        "evidence": accuracy,
        "safety": accuracy,
        "clarity": accuracy,
    }


def _seed_run(root: Path, *, cited_refs=("A1",)) -> Path:
    run_dir = root / "run"
    (run_dir / "workers" / "claude").mkdir(parents=True)
    (run_dir / "evidence").mkdir(parents=True)
    (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
        "A1": {"file_id": "f1", "locator": "p1",
               "excerpt_or_value": "The ledger total is 165.00."},
        "A2": {"file_id": "f1", "locator": "p2",
               "excerpt_or_value": "footnote two"},
    }))
    (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
        "input_snapshot_id": "snap-1",
        "files": [{
            "file_id": "f1", "relative_path": "input.md",
            "sha256": "a" * 64, "parse_status": "parsed", "type": "markdown",
        }],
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
        if kind == "evidence_domain":
            # RC09: ONE batch over every reviewed claim (the replacement for
            # four shallow judge scorecards). ``judge_minority`` makes the first
            # claim carry an evidence-backed dissent so the minority path is
            # still exercised.
            claims = kw.get("claims") or []
            out = []
            for index, claim in enumerate(claims):
                contradict = self.judge_minority
                out.append({
                    "claim_id": claim.get("claim_id"),
                    "support": "contradicted" if contradict else "supported",
                    "sufficiency": "sufficient",
                    "supporting_refs": ["A2"] if contradict else ["A1"],
                    "counter_refs": [],
                    "reason": (
                        "A2 shows the minority position holds"
                        if contradict else "A1 supports the claim as stated"
                    ),
                    "limitations": [],
                })
            return {"claims": out}
        if kind == "judge":
            self._judge_index += 1
            if self.judge_minority and self._judge_index == 4:
                return {"scores": _scores(9.0), "score_source": "model",
                        "evidence_refs": ["A2"], "rationale": "A2 shows the total is right"}
            return {"scores": _scores(2.0), "score_source": "model",
                    "evidence_refs": [], "rationale": "looks wrong"}
        if kind == "challenger":
            return {"challenges": self.challenges}
        if kind == "correction":
            return dict(self.correction)
        if kind == "chief":
            # 10 §4 forbids a catch-all '*' verdict, so the fake answers each
            # listed dispute explicitly — which is what a real chief must do.
            listed = [d.get("dispute_id") for d in kw.get("disputes") or []]
            out = []
            for resolution in self.chief.get("resolutions", []):
                if resolution.get("dispute_id") == "*":
                    out.extend({**resolution, "dispute_id": dispute_id} for dispute_id in listed)
                else:
                    out.append(resolution)
            if not out:
                # A required chief role still ANSWERS every dispute. The fake's
                # default is an explicit unresolved verdict, not silence.
                out = [
                    {"dispute_id": dispute_id, "resolution": "unresolved",
                     "reason": "no evidence settles this dispute"}
                    for dispute_id in listed
                ]
            return {"resolutions": out}
        raise AssertionError(f"unexpected kind {kind}")


class R08RealReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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
            self.assertEqual(kw["candidate_hash"], report.snapshot_v1["snapshot_sha256"],
                             "the challenger is grounded on the frozen snapshot, not a worker-glob hash")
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
        # R-T27/R-T29 + RC09: without a real challenger adapter NO challenge is
        # fabricated — and because the two red-team batches are REQUIRED in the
        # frozen Deep plan, the review is INCOMPLETE rather than silently
        # "unchallenged".
        def plain_judge(*, role=None, kind="judge", run_dir=None, **kw):
            if kind == "evidence_domain":
                return {"claims": [
                    {"claim_id": claim.get("claim_id"), "support": "supported",
                     "sufficiency": "sufficient", "supporting_refs": ["A1"],
                     "reason": "A1 supports"}
                    for claim in kw.get("claims") or []
                ]}
            return {"scores": _scores(5.0), "score_source": "model"}

        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=plain_judge)
        self.assertTrue(report.incomplete)
        self.assertIn("challenger", (report.reason or "").lower())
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
        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertTrue(report.completed, report.reason)
        self.assertIsNone(report.correction_rejected_first)
        # The frozen dispute record is never rewritten by the correction: on
        # disk it keeps exactly the record_dispute shape (challenges == []),
        # while the runtime report carries the correction state.
        for path in (self.run_dir / "review" / "disputes").glob("*.json"):
            on_disk = json.loads(path.read_text())
            self.assertEqual(on_disk["challenges"], [])
            self.assertNotIn("withdrawn_claims", on_disk)
        self.assertTrue(any(d.get("challenges") for d in report.disputes),
                        "runtime disputes carry state that must NOT be written back")
        correction = report.correction
        self.assertEqual(correction["action"], "withdraw")
        self.assertEqual(correction["withdrawn_claims"], [POSITIONS[1]])
        self.assertNotEqual(correction["old_candidate_hash"], correction["new_candidate_hash"])
        events = [json.loads(l) for l in (self.run_dir / "events.jsonl").read_text().splitlines() if l.strip()]
        kinds = [e["kind"] for e in events]
        self.assertIn("CORRECTION_RECORDED", kinds)
        judge_calls = [c for c in evaluator.calls if c[0] == "evidence_domain"]
        self.assertEqual(len(judge_calls), 1, "ONE Evidence/Domain batch over the corrected snapshot")
        for call in judge_calls:
            self.assertEqual(call[2].get("snapshot_sha256"), correction["new_candidate_hash"])
            # RC15: the batch reviews the surviving post-correction claims.
            # The withdrawn claim stays in v2 as a retraction record, but it is
            # not sent for professional support: its empty refs would otherwise
            # make the deterministic layer unresolved while the evaluator
            # answers its true text as supported, and finalize would refuse the
            # whole review as a false supported-vs-evidence conflict.
            live = {
                claim.get("claim_id") for claim in report.snapshot_v2["claims"]
                if claim.get("status") != "withdrawn"
            }
            withdrawn = {
                claim.get("claim_id") for claim in report.snapshot_v2["claims"]
                if claim.get("status") == "withdrawn"
            }
            self.assertTrue(withdrawn, "the fixture must carry a real withdrawal")
            self.assertEqual(
                {claim.get("claim_id") for claim in call[2].get("claims") or []},
                live,
                "the professional batch reviews the surviving POST-correction claims",
            )
            self.assertFalse(
                {claim.get("claim_id") for claim in call[2].get("claims") or []} & withdrawn,
                "a withdrawn claim is never asked for professional support",
            )

    def test_new_claim_requires_a_new_valid_ref(self):
        # R-T28: a NEW substantive claim needs a NEW valid evidence ref —
        # already-cited refs (A1) and unknown refs (GHOST) are refused.
        # F2: it must also QUOTE the excerpt it relies on — a bare anchor id can
        # only be compared with the anchor's own text, so it proves nothing.
        evaluator = RoleAwareEvaluator(correction={
            "action": "revise", "withdrawn_claims": [],
            "new_claims": [
                {"statement": "The total is 150.00",
                 "evidence_refs": [{"anchor_id": "A1", "excerpt_or_value": "total 150.00"}]},
                {"statement": "Ghost claim", "evidence_refs": ["GHOST"]},
                {"statement": "A2 supports a footnote",
                 "evidence_refs": [{"anchor_id": "A2", "excerpt_or_value": "footnote two"}]},
                {"statement": "Bare anchor id", "evidence_refs": ["A2"]},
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
        self.assertEqual(refused["Bare anchor id"], "NO_EXCERPT")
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
        class NoChief:
            supports_challenges = True

            def __call__(self, *, role=None, kind="judge", run_dir=None, **kw):
                if kind == "challenger":
                    return {"challenges": []}
                if kind == "evidence_domain":
                    return {"claims": [
                        {"claim_id": claim.get("claim_id"), "support": "supported",
                         "sufficiency": "sufficient", "supporting_refs": ["A1"],
                         "reason": "A1 supports"}
                        for claim in kw.get("claims") or []
                    ]}
                raise AssertionError(kind)

        self.last_report = report = run_deep_review(self.run_dir, judge_evaluator=NoChief())
        self.assertTrue(report.incomplete, "the chief is a required Deep role")
        self.assertIn("chief", (report.reason or "").lower())
        for record in self._arbitrations().values():
            self.assertEqual(record["resolution"], "unresolved")

    def test_every_real_call_is_charged_to_the_ledger(self):
        # RC09 frozen plan: analysis is deterministic (0 AI), two challengers
        # (2), one correction (1), ONE Evidence/Domain batch (1), one chief (1)
        # = 5 logical calls. No four-scorecard judge loop.
        evaluator = RoleAwareEvaluator(correction={"action": "none"})
        self.last_report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        ledger = json.loads((self.run_dir / "budget-ledger.json").read_text())
        self.assertEqual(ledger["logical_stage_calls"], 5)
        kinds = [call[0] for call in evaluator.calls]
        self.assertEqual(kinds.count("challenger"), 2)
        self.assertEqual(kinds.count("correction"), 1)
        self.assertEqual(kinds.count("evidence_domain"), 1)
        self.assertEqual(kinds.count("chief"), 1)
        self.assertEqual(kinds.count("judge"), 0, "no duplicate four-judge panel")


class ProductionWiringTests(unittest.TestCase):
    """The runner must hand the Deep chain a REAL evaluator when the judge
    HTTP adapter is configured — and honestly nothing when it is not."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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
        config.http_api = {"endpoint_env": "ARENA_JUDGE_ENDPOINT", "api_key_env": "ARENA_JUDGE_KEY",
                           "provider": "openai"}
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
        from arena.review.evaluators import EvaluatorOutputError

        with self.assertRaises(EvaluatorOutputError):
            non_json(kind="judge", role="r", candidate_hash="c", run_dir=self.root, baseline={})
        empty_object = HttpJudgeEvaluator(FakeAdapter("{}"))
        with self.assertRaises(EvaluatorOutputError, msg="an empty object is never a verdict"):
            empty_object(kind="judge", role="r", candidate_hash="c", run_dir=self.root, baseline={})
        bad_type = HttpJudgeEvaluator(FakeAdapter('{"scores": {"accuracy": "high"}}'))
        self.assertEqual(bad_type(kind="judge", role="r", candidate_hash="c", run_dir=self.root, baseline={})["scores"], {}, "non-numeric scores dropped")


class UnusableModelOutputTests(unittest.TestCase):
    """Round-4 review I1/I2: a real model that answers with non-JSON or an
    unusable object is a FAILED role -> Deep INCOMPLETE with the real reason.
    It must never crash the run (I1) nor be recorded as a legitimate empty
    result ("no challenge", "no new evidence", "no chief") with Deep COMPLETED
    (I2)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run_dir = _seed_run(self.root)
        from arena.review.evaluators import HttpJudgeEvaluator

        self.HttpJudgeEvaluator = HttpJudgeEvaluator

    def tearDown(self):
        self.tmp.cleanup()

    def _evaluator(self, text=None, *, texts=None):
        # A real model answers per kind; the fake dispatches on the prompt's
        # kind so one adapter object can serve every role (like HttpJudgeEvaluator).
        answers = {
            "judge": '{"scores": {"accuracy": 5, "completeness": 5, "evidence": 5, "safety": 5, "clarity": 5}, "score_source": "model"}',
            "challenger": '{"challenges": []}',
            "correction": '{"action": "none"}',
        }
        if texts:
            answers.update(texts)
        default = text if text is not None else answers["judge"]

        class FakeAdapter:
            def judge(self, *, messages, run_dir=None):
                import json as _json

                # CR-024: instructions live in the system message; the
                # dispatchable payload is the user message.
                prompt = _json.loads(
                    next(m["content"] for m in messages if m["role"] == "user")
                )
                kind = prompt.get("kind", "judge")
                if kind == "evidence_domain":
                    if "evidence_domain" in answers:
                        text = answers["evidence_domain"]
                    else:
                        claims = ((prompt.get("input") or {}).get("claims") or [])
                        text = _json.dumps({"claims": [
                            {"claim_id": claim.get("claim_id"), "support": "supported",
                             "sufficiency": "sufficient", "supporting_refs": ["A1"],
                             "reason": "A1 supports"}
                            for claim in claims
                        ]})
                elif kind == "chief" and "chief" not in answers:
                    disputes = ((prompt.get("input") or {}).get("disputes") or [])
                    text = _json.dumps({"resolutions": [
                        {"dispute_id": dispute.get("dispute_id"),
                         "resolution": "unresolved", "reason": "no evidence settles this dispute"}
                        for dispute in disputes
                    ]})
                else:
                    text = answers.get(kind, default)
                class E:
                    final_message = text
                    status = "SUCCESS"
                    usage = {}
                return E()

        return self.HttpJudgeEvaluator(FakeAdapter())

    def _judge_files(self):
        out = []
        for path in sorted((self.run_dir / "review" / "judges").glob("*.json")):
            out.append(json.loads(path.read_text()))
        return out

    def test_non_json_judge_output_is_incomplete_not_a_crash(self):
        # I1/RC09: the professional Evidence/Domain batch is the only scoring
        # role left. Non-JSON output is a FAILED role -> INCOMPLETE, never a
        # crash and never a scored record.
        report = run_deep_review(self.run_dir, judge_evaluator=self._evaluator(texts={"evidence_domain": "I cannot answer in JSON"}))
        self.assertFalse(report.completed)
        self.assertTrue(report.incomplete)
        self.assertIn("unusable", (report.reason or "").lower())
        self.assertTrue(all(j.get("scores") is None for j in self._judge_files()),
                        "an unusable answer never turns into scores")

    def test_unparseable_challenger_is_incomplete_not_no_challenge(self):
        # I2: unparseable challenger text was recorded as "challenger raised no
        # challenge" with challenge_status=generated and Deep COMPLETED.
        report = run_deep_review(self.run_dir, judge_evaluator=self._evaluator(texts={"challenger": "sure, here you go"}))
        self.assertFalse(report.completed, "an unusable challenger reply must not complete Deep")
        self.assertTrue(report.incomplete)
        self.assertIn("challenger", (report.reason or "").lower())
        for dispute in report.disputes:
            self.assertNotEqual(dispute["challenge_status"], "generated")

    def test_unparseable_chief_is_incomplete_with_honest_reason(self):
        report = run_deep_review(self.run_dir, judge_evaluator=self._evaluator(texts={"challenger": "ok"}))
        self.assertTrue(report.incomplete)
        self.assertIn("challenger", (report.reason or "").lower())
        # The chief stage is skipped on an incomplete panel; the verdict must
        # say the panel was incomplete — not that no chief existed (M5).
        for record in _arbitrations(self.run_dir).values():
            self.assertEqual(record["resolution"], "unresolved")
            self.assertIn("incomplete", record["reason"].lower())

    def test_legitimate_empty_challenge_list_is_an_explicit_absence(self):
        # A model that genuinely returns {"challenges": []} is NOT a failure:
        # it is recorded as an explicit absence and Deep may complete.
        report = run_deep_review(self.run_dir, judge_evaluator=self._evaluator('{"challenges": []}'))
        self.assertTrue(report.completed, report.reason)
        for dispute in report.disputes:
            self.assertEqual(dispute["challenge_status"], "generated")
            self.assertTrue(all(c["claim"] is None for c in dispute["challenges"]))

    def test_wrong_typed_required_keys_fail_closed_not_coerced(self):
        # Round-4 review: presence-only checks let {"challenges": null} become a
        # legitimate empty list, {"action": "bogus"} become none and
        # {"resolutions": null} become "no verdicts" — all with Deep COMPLETED.
        cases = {
            "challenges_null": {"challenger": '{"challenges": null}'},
            "challenges_string": {"challenger": '{"challenges": "none"}'},
            "action_bogus": {"correction": '{"action": "bogus"}'},
            "action_null": {"correction": '{"action": null}'},
            "resolutions_null": {"chief": '{"resolutions": null}'},
            "evidence_domain_claims_null": {"evidence_domain": '{"claims": null}'},
        }
        for name, texts in cases.items():
            with self.subTest(case=name):
                root = Path(self.tmp.name) / name
                root.mkdir()
                run_dir = _seed_run(root)
                report = run_deep_review(run_dir, judge_evaluator=self._evaluator(texts=texts))
                self.assertFalse(report.completed, f"{name} completed against a schema error")
                self.assertTrue(report.incomplete)
                self.assertIn("unusable", (report.reason or "").lower())

    def test_unparseable_chief_failure_is_exercised(self):
        # The earlier chief test only broke the challenger stage; this breaks the
        # CHIEF stage itself (valid judge/challenger/correction, unusable chief).
        report = run_deep_review(
            self.run_dir,
            judge_evaluator=self._evaluator(texts={"chief": "I refuse to answer"}),
        )
        self.assertFalse(report.completed)
        self.assertIn("chief", (report.reason or "").lower())
        for record in _arbitrations(self.run_dir).values():
            self.assertEqual(record["resolution"], "unresolved")
            self.assertIn("failed", record["reason"].lower())

    def test_judge_evidence_refs_are_verified_against_anchors(self):
        # M6: professional refs get the same verification as challenger/chief
        # refs. A resolvable anchor is kept; an unknown one is recorded as
        # rejected, never used as evidence.
        def ed(*, kind="evidence_domain", run_dir=None, **kw):
            claims = kw.get("claims") or []
            return {"claims": [
                {"claim_id": claim.get("claim_id"), "support": "supported",
                 "sufficiency": "sufficient",
                 "supporting_refs": ["A2", "GHOST"], "reason": "A2 supports"}
                for claim in claims
            ]}

        report = run_deep_review(self.run_dir, judge_evaluator=ed)
        reviews = self._judge_files()
        self.assertTrue(reviews)
        self.assertEqual({review["role"] for review in reviews}, {"evidence_domain"})
        for review in reviews:
            self.assertEqual(review["evidence_refs"], ["A2"])
            self.assertNotIn("GHOST", review["evidence_refs"])
        for verdict in report.evidence_domain["claims"].values():
            self.assertEqual(verdict["rejected_refs"], ["GHOST"])


class PersistenceTests(unittest.TestCase):
    """Round-4 review I3: real challenger / correction / minority outputs must
    be persisted — the Web review payload reads disk, not the in-memory report."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run_dir = _seed_run(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_challenges_correction_and_minority_are_persisted(self):
        evaluator = RoleAwareEvaluator(
            challenges=[{"claim": POSITIONS[0], "counter_evidence_refs": ["A1"],
                         "reason": "A1 contradicts", "suggestion": "lower", "unresolved_reason": None}],
            correction={"action": "withdraw", "withdrawn_claims": [POSITIONS[1]],
                        "new_claims": [], "rationale": "F-2 unsupported"},
            judge_minority=True,
            chief={"resolutions": [{"dispute_id": "*", "resolution": "amended",
                                    "reason": "A2 carries", "evidence_refs": ["A2"],
                                    "minority_opinion": "judge citing A2"}]},
        )
        run_deep_review(self.run_dir, judge_evaluator=evaluator)
        challenges_dir = self.run_dir / "review" / "challenges"
        self.assertTrue(challenges_dir.is_dir(), "challenge records never persisted")
        records = {p.stem: json.loads(p.read_text()) for p in challenges_dir.glob("*.json")}
        self.assertEqual(len(records), 2)
        by_position = {r["positions"][0]: r for r in records.values()}
        self.assertEqual(by_position[POSITIONS[0]]["challenges"][0]["counter_evidence_refs"], ["A1"])
        self.assertTrue(by_position[POSITIONS[0]]["record_hash"])
        self.assertTrue(by_position[POSITIONS[0]]["minority_opinions"], "minority opinion not persisted")
        self.assertEqual(by_position[POSITIONS[0]]["chief_minority_opinion"], "judge citing A2")
        correction = json.loads((self.run_dir / "review" / "correction" / "correction.json").read_text())
        self.assertEqual(correction["action"], "withdraw")
        self.assertEqual(correction["rationale"], "F-2 unsupported")
        self.assertNotEqual(correction["old_candidate_hash"], correction["new_candidate_hash"])
        self.assertTrue(correction["record_hash"])
        # The frozen dispute record itself is append-only and untouched.
        for path in (self.run_dir / "review" / "disputes").glob("*.json"):
            self.assertEqual(json.loads(path.read_text())["challenges"], [])

    def test_an_unmatched_withdrawal_is_recorded_not_silently_dropped(self):
        """F15: a correction naming a statement the snapshot does not contain.

        The name used to vanish, so the correction looked like it withdrew
        nothing "because there was no new evidence" — a reader could not tell
        that the model asked to retract something the reviewed set never held.
        """
        evaluator = RoleAwareEvaluator(
            correction={"action": "withdraw",
                        "withdrawn_claims": ["C99 was never a claim here."],
                        "new_claims": [], "rationale": "hallucinated withdrawal"},
        )
        report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        correction = json.loads(
            (self.run_dir / "review" / "correction" / "correction.json").read_text()
        )
        self.assertEqual(
            correction["unmatched_withdrawals"], ["C99 was never a claim here."]
        )
        self.assertEqual(correction["rejected_reason"], "CORRECTION_WITHDRAWAL_UNMATCHED")
        self.assertEqual(correction["withdrawn_claim_ids"], [])
        # The event stream carries the same fact, so it survives the record.
        events = [
            json.loads(line) for line in
            (self.run_dir / "events.jsonl").read_text().splitlines() if line.strip()
        ]
        recorded = [
            event for event in events
            if event.get("kind") == "CORRECTION_UNMATCHED_WITHDRAWAL"
        ]
        self.assertTrue(recorded, "the unmatched withdrawal left no trace in the event stream")
        self.assertEqual(
            recorded[0]["payload"]["unmatched_withdrawals"],
            ["C99 was never a claim here."],
        )
        # No claim was retired by the phantom withdrawal.
        for claim in report.snapshot_v1["claims"]:
            self.assertNotEqual(claim["status"], "withdrawn")

    def test_persistence_failure_marks_deep_incomplete(self):
        # Round-4 review: silently swallowing a persistence OSError allowed
        # completed=True while the records a reader depends on were absent.
        from unittest import mock

        import arena.review.deep as deep_module

        evaluator = RoleAwareEvaluator(
            challenges=[{"claim": POSITIONS[0], "counter_evidence_refs": ["A1"],
                         "reason": "A1 contradicts", "suggestion": "lower", "unresolved_reason": None}],
            correction={"action": "withdraw", "withdrawn_claims": [POSITIONS[1]],
                        "new_claims": [], "rationale": "F-2 unsupported"},
        )

        def boom(path, payload):
            raise OSError("disk full (simulated)")

        with mock.patch.object(deep_module, "_write_record", boom):
            report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        self.assertFalse(report.completed, "a review whose records were not persisted is not complete")
        self.assertTrue(report.incomplete)
        self.assertIn("persist", (report.reason or "").lower())
        self.assertFalse((self.run_dir / "review" / "challenges").exists())

    def test_each_persistence_guard_is_independently_load_bearing(self):
        # Round-4 closure review: prove each guard separately (a single-guard
        # revert must not stay green because the other guard masks it).
        from unittest import mock

        import arena.review.deep as deep_module

        evaluator = RoleAwareEvaluator(
            challenges=[{"claim": POSITIONS[0], "counter_evidence_refs": ["A1"],
                         "reason": "r", "suggestion": "s", "unresolved_reason": None}],
            correction={"action": "withdraw", "withdrawn_claims": [POSITIONS[1]],
                        "new_claims": [], "rationale": "x"},
        )
        real_writer = deep_module._write_record
        for only in ("challenges", "correction"):
            with self.subTest(scope=only):
                root = Path(self.tmp.name) / only
                root.mkdir()
                run_dir = _seed_run(root)

                def failing(path, payload, _only=only):
                    if _only in Path(path).parts:
                        raise OSError(f"simulated {_only} failure")
                    return real_writer(path, payload)

                with mock.patch.object(deep_module, "_write_record", failing):
                    report = run_deep_review(run_dir, judge_evaluator=evaluator)
                self.assertFalse(report.completed, f"{only} persistence failure must not complete")
                self.assertIn("persist", (report.reason or "").lower())

    def test_unmatched_challenges_are_attributed_per_dispute(self):
        # CR-004: a challenge that matches one position must NOT appear in that
        # dispute's unmatched list, while an orphan appears in every dispute.
        evaluator = RoleAwareEvaluator(challenges=[
            {"claim": POSITIONS[0], "counter_evidence_refs": ["A1"],
             "reason": "matches", "suggestion": "s", "unresolved_reason": None},
            {"claim": "an orphan claim", "counter_evidence_refs": ["A2"],
             "reason": "orphan", "suggestion": "s", "unresolved_reason": None},
        ])
        report = run_deep_review(self.run_dir, judge_evaluator=evaluator)
        by_position = {d["positions"][0]: d for d in report.disputes}
        own = by_position[POSITIONS[0]]
        other = by_position[POSITIONS[1]]
        self.assertEqual({u["claim"] for u in own["unmatched_challenges"]}, {"an orphan claim"})
        self.assertEqual({u["claim"] for u in other["unmatched_challenges"]},
                         {"an orphan claim", POSITIONS[0]})

    def test_web_review_payload_shows_persisted_challenges(self):
        import threading
        from arena.web.app import create_server

        evaluator = RoleAwareEvaluator(
            challenges=[{"claim": POSITIONS[0], "counter_evidence_refs": ["A1"],
                         "reason": "A1 contradicts", "suggestion": "lower", "unresolved_reason": None}],
        )
        run_deep_review(self.run_dir, judge_evaluator=evaluator)
        # The Web payload reads runs/<id>; mirror the deep run dir there.
        import shutil

        (self.root / "runs").mkdir(exist_ok=True)
        shutil.copytree(self.run_dir, self.root / "runs" / "run", dirs_exist_ok=True)
        server = create_server(self.root)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            import http.client

            body = json.dumps({"code": server.app.sessions.issue_code(), "landing_path": "/"})
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            conn.request("POST", "/api/v1/session/exchange", body=body,
                         headers={"Content-Type": "application/json",
                                  "Origin": f"http://127.0.0.1:{server.server_port}"})
            resp = conn.getresponse()
            resp.read()
            cookie = resp.getheader("Set-Cookie", "").split(";")[0]
            token = cookie.split("=", 1)[1]
            conn.close()
            # The operator grants this session the run (ADR-R01 full session).
            server.app.sessions.grant_run(token, "run")
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            conn.request("GET", "/api/v1/runs/run/review", headers={"Cookie": cookie,
                                                                   "Origin": f"http://127.0.0.1:{server.server_port}"})
            resp = conn.getresponse()
            payload = json.loads(resp.read().decode())
            conn.close()
            self.assertEqual(resp.status, 200, payload)
            with_challenges = [d for d in payload["disputes"] if d["positions"] == [POSITIONS[0]]]
            self.assertEqual(with_challenges[0]["challenges"][0]["counter_evidence_refs"], ["A1"])
            self.assertIn("correction", payload)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)


class EvidenceContextTests(unittest.TestCase):
    """Round-4 review I5/M7: the production payload must carry anonymized
    claims + frozen anchors + checks + rubric so a real model can ground its
    refs — and never candidate identity."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run_dir = _seed_run(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_production_anchor_schema_yields_locator_and_bounded_excerpt(self):
        # Round-4 review: build_evidence_context read legacy keys (locator /
        # excerpt) while evidence/anchors.py stores locator_payload /
        # excerpt_or_value — every production anchor arrived blank, so I5 was
        # not actually closed. This uses the REAL builder output.
        from arena.evidence.anchors import build_anchor_dictionary
        from arena.review.evaluators import EXCERPT_CHARS, build_evidence_context

        long_text = "x" * (EXCERPT_CHARS * 2)
        anchors = build_anchor_dictionary(
            [
                {"file_id": "f1", "locator_type": "text",
                 "locator_payload": {"page": 3, "line": 12},
                 "source_hash": "s" * 32, "excerpt_or_value": long_text},
                {"file_id": "f1", "locator_type": "csv",
                 "locator_payload": {"row": 7, "column": "B"},
                 "source_hash": "s" * 32, "excerpt_or_value": "165.00"},
            ],
            input_snapshot_id="snap-1",
            extractor_version="1.0",
        )
        (self.run_dir / "evidence" / "anchors.json").write_text(json.dumps(anchors))
        context = build_evidence_context(self.run_dir)
        self.assertEqual(len(context["anchors"]), 2)
        by_type = {a["locator_type"]: a for a in context["anchors"]}
        text_anchor = by_type["text"]
        self.assertEqual(text_anchor["locator"], {"page": 3, "line": 12})
        self.assertEqual(len(text_anchor["excerpt"]), EXCERPT_CHARS, "excerpt must be bounded")
        csv_anchor = by_type["csv"]
        self.assertEqual(csv_anchor["locator"], {"row": 7, "column": "B"})
        self.assertEqual(csv_anchor["excerpt"], "165.00")

    def test_numeric_excerpt_is_also_bounded(self):
        # CR-001 follow-up: a real JSON NUMBER (not a numeric-looking string)
        # must be bounded by the same 400-char limit.
        from arena.review.evaluators import EXCERPT_CHARS, build_evidence_context

        (self.run_dir / "evidence" / "anchors.json").write_text(json.dumps({
            "A": {"anchor_id": "A", "locator_type": "csv",
                  "locator_payload": {"row": 2, "column": "C"},
                  "excerpt_or_value": int("9" * 500)},
            "B": {"anchor_id": "B", "locator_type": "csv",
                  "locator_payload": {"row": 3, "column": "D"},
                  "excerpt_or_value": 165},
        }))
        context = build_evidence_context(self.run_dir)
        by_id = {a["anchor_id"]: a for a in context["anchors"]}
        self.assertEqual(len(by_id["A"]["excerpt"]), EXCERPT_CHARS)
        self.assertEqual(by_id["B"]["excerpt"], "165")

    def test_payload_carries_evidence_context_without_candidate_identity(self):
        from arena.review.evaluators import HttpJudgeEvaluator

        captured = []

        class FakeAdapter:
            def judge(self, *, messages, run_dir=None):
                captured.append(json.loads(
                    next(m["content"] for m in messages if m["role"] == "user")
                ))
                class E:
                    final_message = '{"scores": {"accuracy": 5, "completeness": 5, "evidence": 5, "safety": 5, "clarity": 5}}'
                    status = "SUCCESS"
                    usage = {}
                return E()

        run_deep_review(self.run_dir, judge_evaluator=HttpJudgeEvaluator(FakeAdapter()))
        self.assertTrue(captured)
        for prompt in captured:
            context = prompt["evidence_context"]
            self.assertEqual(sorted(c["statement"] for c in context["claims"]), sorted(POSITIONS))
            self.assertEqual({a["anchor_id"] for a in context["anchors"]}, {"A1", "A2"})
            self.assertTrue(context["checks"])
            self.assertNotIn("claude", json.dumps(prompt), "candidate identity leaked to the judge")
            self.assertNotIn("workers", json.dumps(prompt))

    def test_deep_roles_are_grounded_on_the_snapshot_not_every_worker(self):
        """F4: the judge/challenger/correction/chief were grounded by globbing
        workers/*/result.json while the snapshot claims sat unused.

        A worker that is NOT in the reviewed snapshot must not reach the model:
        an ineligible candidate's finding appearing in the judge prompt would
        let unreviewed material influence the verdict.
        """
        from arena.review.evaluators import HttpJudgeEvaluator, build_evidence_context

        # A second worker that is NOT an eligible frozen candidate: the snapshot
        # must not contain it, and it must never reach a model prompt.
        (self.run_dir / "workers" / "extra").mkdir(parents=True, exist_ok=True)
        (self.run_dir / "workers" / "extra" / "result.json").write_text(json.dumps({
            "summary": "extra",
            "findings": [{"finding_id": "F-X", "statement": "UNREVIEWED LEAK",
                          "evidence_refs": [{"anchor_id": "A1"}]}],
        }))
        manifest_path = self.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["workers"] = {
            "claude": {"status": "SUCCESS", "eligible": True, "current_attempt_id": "a-claude"},
            "extra": {"status": "FAILED", "eligible": False, "current_attempt_id": "a-extra"},
        }
        manifest_path.write_text(json.dumps(manifest))
        from arena.runtime.events import append

        append(self.run_dir / "events.jsonl", "RESULT_FROZEN", {"attempt_id": "a-claude"},
               idempotency_key="rf-claude", run_id="run")
        captured = []

        class FakeAdapter:
            def judge(self, *, messages, run_dir=None):
                captured.append(json.loads(
                    next(m["content"] for m in messages if m["role"] == "user")
                ))
                class E:
                    final_message = '{"scores": {"accuracy": 5, "completeness": 5, "evidence": 5, "safety": 5, "clarity": 5}}'
                    status = "SUCCESS"
                    usage = {}
                return E()

        run_deep_review(self.run_dir, judge_evaluator=HttpJudgeEvaluator(FakeAdapter()))
        self.assertTrue(captured)
        for prompt in captured:
            blob = json.dumps(prompt, ensure_ascii=False)
            self.assertNotIn("UNREVIEWED LEAK", blob,
                             "a worker outside the reviewed snapshot reached the model prompt")
            self.assertEqual(prompt["evidence_context"]["scope"], "snapshot")

        # And the context builder itself refuses to glob when claims are given.
        context = build_evidence_context(self.run_dir, claims=[
            {"claim_id": "A:F-1", "statement": POSITIONS[0],
             "evidence_refs": [{"anchor_id": "A1"}]},
        ])
        self.assertEqual(context["scope"], "snapshot")
        self.assertEqual([c["statement"] for c in context["claims"]], [POSITIONS[0]])


def _arbitrations(run_dir):
    return {p.name: json.loads(p.read_text()) for p in (run_dir / "review" / "arbitration").glob("*.json")}


class RunnerProductionChainTests(unittest.TestCase):
    """End-to-end: a Deep run hands the chain a REAL evaluator when the judge
    adapter is configured, and fails honestly when the endpoint is down."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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
        config.http_api = {"endpoint_env": "ARENA_JUDGE_ENDPOINT", "api_key_env": "ARENA_JUDGE_KEY",
                           "provider": "openai"}
        os.environ["ARENA_JUDGE_ENDPOINT"] = "http://127.0.0.1:9/v1"  # closed port: no retry
        os.environ["ARENA_JUDGE_KEY"] = "test-key"
        run_id = start_run(self.root, self.task, self.source, config, review_depth="Deep")
        wait_run(self.root, run_id, timeout=60)
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        deep = manifest["review"]["deep"]
        self.assertEqual(deep["evaluator_source"], "http_api", "the real evaluator must be wired in")
        self.assertFalse(deep["completed"], "an unreachable judge never yields a completed Deep review")
        self.assertTrue(deep["incomplete"])
        self.assertIn("usable output", deep["reason"])
        review_dir = self.root / "runs" / run_id / "review"
        judge_files = list((review_dir / "judges").glob("*.json"))
        for path in judge_files:
            self.assertIsNone(json.loads(path.read_text()).get("scores"),
                              "no judge may carry scores from a failed adapter")


class ArbitrationCountRobustnessTests(unittest.TestCase):
    """CR-005: unreadable / non-object arbitration artifacts never break the
    manifest summary (and are never counted as resolved)."""

    def test_non_object_and_malformed_artifacts_are_not_resolved(self):
        from arena.runner import _count_resolved_arbitrations

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            directory = Path(tmp)
            bodies = {
                "a.json": '{"resolution": "accepted"}',
                "b.json": '{"resolution": "unresolved"}',
                "c.json": "{not json",
                "d.json": "[]",
                "e.json": "null",
                "f.json": '"a string"',
                "g.json": "3",
            }
            for name, body in bodies.items():
                (directory / name).write_text(body)
            # Invalid UTF-8 raises UnicodeDecodeError (a ValueError, not OSError).
            (directory / "h.json").write_bytes(b"\xff\xfe")
            # A >=4300 digit integer literal makes json.loads raise PLAIN
            # ValueError (CPython int-string conversion limit), not
            # JSONDecodeError — the invariant must survive that too.
            (directory / "i.json").write_text('{"resolution": ' + "1" * 5000 + "}")
            # Deeply nested JSON raises RecursionError (RuntimeError, not
            # ValueError) — it must not abort finalization either.
            (directory / "l.json").write_text("[" * 50000 + "0" + "]" * 50000)
            # Only explicit decided verdicts count: an unknown string or a number
            # is NOT a resolution the summary may claim.
            (directory / "j.json").write_text('{"resolution": "bogus"}')
            (directory / "k.json").write_text('{"resolution": 123}')
            self.assertEqual(_count_resolved_arbitrations(directory), 1)

    def test_resolved_allowlist_is_explicit(self):
        from arena.runner import _count_resolved_arbitrations

        for body, expected in (
            ('{"resolution": "accepted"}', 1),
            ('{"resolution": "rejected"}', 1),
            ('{"resolution": "amended"}', 1),
            ('{"resolution": "unresolved"}', 0),
            ('{"resolution": "bogus"}', 0),
            ('{"resolution": 123}', 0),
            ('{"resolution": null}', 0),
            # Unhashable values must not raise TypeError from frozenset membership.
            ('{"resolution": []}', 0),
            ('{"resolution": {}}', 0),
            ('{"resolution": [1, 2]}', 0),
            ('{}', 0),
        ):
            with self.subTest(body=body):
                with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                    (Path(tmp) / "x.json").write_text(body)
                    self.assertEqual(_count_resolved_arbitrations(Path(tmp)), expected)


if __name__ == "__main__":
    unittest.main()
