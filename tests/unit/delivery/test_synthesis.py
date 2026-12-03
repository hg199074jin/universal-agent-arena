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
        self.workers = self.run_dir / "workers" / "claude"
        self.workers.mkdir(parents=True)
        (self.workers / "result.json").write_text(
            json.dumps({"findings": [{"claim_id": "c1"}, {"claim_id": "c2"}, {"claim_id": "c3"}]})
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
        md = (delivery_dir / "delivery.md").read_text()
        doc = json.loads((delivery_dir / "delivery.json").read_text())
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


if __name__ == "__main__":
    unittest.main()
