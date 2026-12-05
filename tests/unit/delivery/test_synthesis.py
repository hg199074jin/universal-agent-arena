"""BA04/BA-T09/T10: synthesis only from decided claims; blind preview; consistent MD/JSON."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.delivery.synthesis import build_delivery
from arena.delivery.validation import validate_delivery
from arena.delivery.version import RunContext, create_decision


class SynthesisTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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

    def test_only_decided_claims_are_delivered(self):
        delivery = build_delivery(self.context, delivery_id="d1", delivery_strategy="winner")
        statuses = {claim["claim_id"]: claim["status"] for claim in delivery["claims"]}
        self.assertEqual(statuses["c1"], "included")
        self.assertEqual(statuses["c2"], "excluded")  # reject never revives
        self.assertEqual(statuses["c3"], "unresolved")  # new claim re-verification required
        self.assertTrue(delivery["anonymous_projection"])

    def test_md_and_json_are_consistent(self):
        delivery = build_delivery(self.context, delivery_id="d2", delivery_strategy="fusion")
        delivery_dir = self.run_dir / "deliveries" / "d2"
        md = (delivery_dir / "v1.md").read_text()
        doc = json.loads((delivery_dir / "v1.json").read_text())
        self.assertIn("c1", md)
        self.assertNotIn("**c2**: included", md)  # rejected claim is not delivered as content
        self.assertEqual(doc["delivery_md_sha256"], __import__("hashlib").sha256(md.encode()).hexdigest())
        self.assertEqual(doc["version"], 1)

    def test_validation_reports_unresolved_without_blocking(self):
        delivery = build_delivery(self.context, delivery_id="d3")
        result = validate_delivery(self.context, delivery)
        self.assertTrue(result["valid"])
        self.assertEqual(result["unresolved"], ["c3"])

    def test_validation_rejects_included_claim_without_decision(self):
        delivery = build_delivery(self.context, delivery_id="d4")
        delivery["claims"][0]["decision"] = {}
        result = validate_delivery(self.context, delivery)
        self.assertFalse(result["valid"])
        self.assertTrue(any("no decision record" in problem for problem in result["problems"]))

    def test_blind_compromised_is_recorded_not_blocking(self):
        (self.run_dir / "manifest.json").write_text(json.dumps({"blind_compromised": True}))
        delivery = build_delivery(self.context, delivery_id="d5")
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

        delivery = build_delivery(self.context, delivery_id="d-bound")
        self.assertNotIn(
            target,
            [claim["claim_id"] for claim in delivery["body_claims"]],
            "a decision made against a different snapshot delivered the current content",
        )
        log = {entry["claim_id"]: entry for entry in delivery["review_log"]}
        self.assertIn("re-decision is required", log[target]["note"])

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
        delivery = build_delivery(self.context, delivery_id="d-retire")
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
