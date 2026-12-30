"""BA04/BA-T09/T10: synthesis only from decided claims; blind preview; consistent MD/JSON."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.delivery.synthesis import build_delivery
from arena.delivery.validation import validate_delivery
from arena.delivery.version import RunContext, create_decision
from arena.review.claims import snapshot_v1
from arena.review.rubric import build_rubric
from arena.review.support import record_support


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        self.context = RunContext(self.run_dir)
        create_decision(self.context, claim_id="c1", decision_type="accept", reason="supported by A1")
        create_decision(self.context, claim_id="c2", decision_type="reject", reason="not supported")
        # 10 §5: a delivered body row must carry evidence that RESOLVES. The
        # fixture therefore has a real frozen anchor dictionary and findings
        # that quote it — a delivery with no citations is now refused.
        evidence = self.run_dir / "evidence"
        evidence.mkdir(parents=True)
        (evidence / "anchors.json").write_text(json.dumps({
            "A1": {
                "anchor_id": "A1",
                "file_id": "F1",
                "content_hash": "1" * 64,
                "excerpt_or_value": "Payment due within 30 days.",
                "locator_payload": {"path": "notes.md", "kind": "md"},
            }
        }))
        self.workers = self.run_dir / "workers" / "claude"
        self.workers.mkdir(parents=True)
        ref = [{"anchor_id": "A1", "excerpt_or_value": "Payment due within 30 days."}]
        (self.workers / "result.json").write_text(
            json.dumps({"findings": [
                {"claim_id": "c1", "statement": "Payment is due within 30 days.", "evidence_refs": ref},
                {"claim_id": "c2", "statement": "Payment is overdue.", "evidence_refs": ref},
                {"claim_id": "c3", "statement": "Payment is disputed.", "evidence_refs": ref},
            ]})
        )
        self.judge = self.run_dir / "judge"
        self.judge.mkdir()
        (self.judge / "verdict.md").write_text("# Verdict\n")
        (self.judge / "scorecard.json").write_text(json.dumps({"winner_slot": "A", "accuracy": 90}))
    def tearDown(self):
        self.tmp.cleanup()

    def _deliver(self, **kwargs):
        """Record test-only L3/L4 support for the snapshot delivery will read.

        These tests exercise synthesis mechanics, not professional judgement.
        The fixture is created lazily so tests that add a second candidate
        before delivering still snapshot the full frozen worker set.
        """
        from arena.review.claims import latest_snapshot

        snapshot = latest_snapshot(self.run_dir) or snapshot_v1(
            self.run_dir, rubric=build_rubric("Document")
        )
        for claim in snapshot["claims"]:
            record_support(
                self.run_dir,
                claim=claim,
                snapshot_sha256=snapshot["snapshot_sha256"],
                support_status="supported",
                sufficiency_status="sufficient",
                reason="explicit test fixture support",
                supporting_refs=[
                    ref.get("anchor_id") for ref in claim.get("evidence_refs") or []
                    if isinstance(ref, dict) and ref.get("anchor_id")
                ],
                checks=[],
                rubric_hash=claim.get("rubric_hash"),
                evaluator_source="test_fixture",
            )
        return build_delivery(self.context, **kwargs)

    def test_only_decided_claims_are_delivered(self):
        delivery = self._deliver(delivery_id="d1", delivery_strategy="winner")
        statuses = {claim["claim_id"]: claim["status"] for claim in delivery["claims"]}
        # F17: the canonical identity is "<slot>:<legacy_id>". The operator's
        # decision on "c1" is mapped onto it (the legacy id is unambiguous
        # here), so the decision is not silently detached from its claim.
        self.assertEqual(statuses["A:c1"], "included")
        self.assertEqual(statuses["A:c2"], "excluded")  # reject never revives
        self.assertEqual(statuses["A:c3"], "unresolved")  # new claim re-verification required
        self.assertTrue(delivery["anonymous_projection"])

    def test_an_ambiguous_legacy_id_decision_is_not_guessed(self):
        """F17/11 §1: two candidates reusing one legacy id cannot be matched.

        Guessing would attach the operator's decision to a claim they may never
        have seen, so the decision stays unmatched and is reported unresolved.
        """
        for worker, statement in (("w2", "Another candidate's C1"),):
            worker_dir = self.run_dir / "workers" / worker
            worker_dir.mkdir(parents=True)
            (worker_dir / "result.json").write_text(json.dumps({"findings": [
                {"claim_id": "c1", "statement": statement,
                 "evidence_refs": [{"anchor_id": "A1", "excerpt_or_value": "Payment due within 30 days."}]},
            ]}))
        (self.run_dir / "progress-map.json").write_text(json.dumps({"A": "claude", "B": "w2"}))

        delivery = self._deliver(delivery_id="d6", delivery_strategy="fusion")

        # Neither A:c1 nor B:c1 may receive the decision by guesswork.
        by_id = {claim["claim_id"]: claim for claim in delivery["claims"]}
        self.assertNotEqual(by_id.get("A:c1", {}).get("status"), "included")
        self.assertNotEqual(by_id.get("B:c1", {}).get("status"), "included")
        unresolved = {entry["claim_id"] for entry in delivery["review_log"]
                      if entry["status"] == "unresolved"}
        self.assertIn("c1", unresolved, "the ambiguous decision must stay visibly unmatched")

    def test_md_and_json_are_consistent(self):
        delivery = self._deliver(delivery_id="d2", delivery_strategy="fusion")
        delivery_dir = self.run_dir / "deliveries" / "d2"
        md = (delivery_dir / "v1.md").read_text()
        doc = json.loads((delivery_dir / "v1.json").read_text())
        self.assertIn("c1", md)
        self.assertNotIn("**c2**: included", md)  # rejected claim is not delivered as content
        self.assertEqual(doc["delivery_md_sha256"], __import__("hashlib").sha256(md.encode()).hexdigest())
        self.assertEqual(doc["version"], 1)

    def test_validation_reports_unresolved_without_blocking(self):
        delivery = self._deliver(delivery_id="d3")
        result = validate_delivery(self.context, delivery)
        self.assertTrue(result["valid"])
        self.assertEqual(result["unresolved"], ["A:c3"])

    def test_validation_rejects_included_claim_without_decision(self):
        delivery = self._deliver(delivery_id="d4")
        delivery["claims"][0]["decision"] = {}
        result = validate_delivery(self.context, delivery)
        self.assertFalse(result["valid"])
        self.assertTrue(any("no decision record" in problem for problem in result["problems"]))

    def test_blind_compromised_is_recorded_not_blocking(self):
        (self.run_dir / "manifest.json").write_text(json.dumps({"blind_compromised": True}))
        delivery = self._deliver(delivery_id="d5")
        self.assertTrue(delivery["blind_compromised"])
        self.assertTrue(delivery["anonymous_projection"])

    def test_a_decision_bound_to_another_snapshot_does_not_deliver(self):
        """F13: a decision follows its claim ID onto content the operator never saw.

        `create_decision` used to record only claim_id/type/reason. A re-review
        that rewrote the same claim id's statement/amount/evidence would ship
        the operator's "accept" for text they never read.
        """
        from arena.delivery.version import create_decision as _create
        from arena.review.claims import snapshot_v1

        # Bind a decision to the reviewed snapshot, then rewrite that snapshot
        # under the same claim id (a second review pass with new content).
        snapshot = snapshot_v1(self.run_dir)
        target = snapshot["claims"][0]["claim_id"]
        decision = _create(
            self.context, claim_id=target, decision_type="accept", reason="looks right"
        )
        self.assertEqual(decision["snapshot_sha256"], snapshot["snapshot_sha256"])

        path = self.run_dir / "review" / "claims" / "v1.json"
        rewritten = json.loads(path.read_text())
        for claim in rewritten["claims"]:
            if claim["claim_id"] == target:
                claim["statement"] = "REWRITTEN AFTER APPROVAL"
        # Re-freeze with a correct content hash so the file is valid-but-different.
        import hashlib

        body = {key: value for key, value in rewritten.items()
                if key not in {"snapshot_sha256", "record_hash", "created_at"}}
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        rewritten["snapshot_sha256"] = hashlib.sha256(canonical.encode()).hexdigest()
        path.write_text(json.dumps(rewritten, ensure_ascii=False, indent=2, sort_keys=True) + "\n")

        # RC03: the rewritten snapshot no longer matches its frozen event, so
        # the stronger outcome is a refusal to deliver from unproven content.
        with self.assertRaises(RuntimeError):
            self._deliver(delivery_id="d-bound")

    def test_a_chief_rejection_retires_the_claim_from_the_body(self):
        """F8: a chief `rejected` verdict was never consumed by synthesis.

        The chief could reject a dispute and its claims still shipped as
        accepted facts — "拒绝项不得复活" was unenforced.
        """
        from arena.review.arbitration import arbitrate
        from arena.review.claims import snapshot_v1

        snapshot = snapshot_v1(self.run_dir)
        target = snapshot["claims"][0]["claim_id"]
        create_decision(self.context, claim_id=target, decision_type="accept", reason="operator ok")
        arbitrate(
            self.run_dir,
            dispute_id="d-retire",
            resolution="rejected",
            reason="the chief found the citation does not support the claim",
            evidence_refs=["A1"],
            claim_ids=[target],
            snapshot_sha256=snapshot["snapshot_sha256"],
        )
        delivery = self._deliver(delivery_id="d-retire")
        self.assertNotIn(
            target,
            [claim["claim_id"] for claim in delivery["body_claims"]],
            "a chief-rejected claim entered the report body",
        )
        log = {entry["claim_id"]: entry for entry in delivery["review_log"]}
        self.assertEqual(log[target]["status"], "rejected_by_chief")

    def test_a_verdict_for_another_snapshot_does_not_retire_a_claim(self):
        """F8: a verdict binds the snapshot it was decided against."""
        from arena.review.arbitration import arbitrate, rejected_claim_ids
        from arena.review.claims import snapshot_v1

        snapshot = snapshot_v1(self.run_dir)
        target = snapshot["claims"][0]["claim_id"]
        arbitrate(
            self.run_dir,
            dispute_id="d-other",
            resolution="rejected",
            reason="decided against a different claim set",
            evidence_refs=["A1"],
            claim_ids=[target],
            snapshot_sha256="0" * 64,
        )
        self.assertEqual(
            rejected_claim_ids(self.run_dir, snapshot_sha256=snapshot["snapshot_sha256"]),
            set(),
            "a verdict for another snapshot was applied to this one",
        )


if __name__ == "__main__":
    unittest.main()
