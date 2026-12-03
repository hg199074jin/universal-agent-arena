"""BB01/BB-T02/T03: L3/L4 checks are evidence-faithful; ClaimGroup is deterministic."""
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from arena.evidence.claims import check_sufficiency, check_support
from arena.evidence.groups import build_claim_groups


class SupportCheckTests(unittest.TestCase):
    def test_support_levels(self):
        fact = {"claim_id": "c1", "kind": "fact", "statement": "s", "evidence": ["A1"], "counter": []}
        supported = check_support(fact, anchors={"A1": {"anchor_id": "A1"}}, evidence_ok=True)
        self.assertEqual(supported["support_status"], "supported")
        contradicted = check_support(
            {**fact, "counter": ["A2"]},
            anchors={"A1": {"anchor_id": "A1"}, "A2": {"anchor_id": "A2"}},
            evidence_ok=True,
        )
        self.assertEqual(contradicted["support_status"], "contradicted")
        missing = check_support({**fact, "evidence": []}, anchors={}, evidence_ok=False)
        self.assertIn(missing["support_status"], {"partial", "unresolved"})

    def test_inference_cannot_masquerade_as_fact(self):
        inference = {"claim_id": "c2", "kind": "inference", "statement": "s", "evidence": ["A1"]}
        result = check_support(inference, anchors={"A1": {"anchor_id": "A1"}}, evidence_ok=True)
        self.assertLessEqual(result["support_status_rank"], 2)  # <= partial for inference
        sufficiency = check_sufficiency(
            {"claim_id": "c2", "kind": "inference", "statement": "s", "evidence": ["A1"]},
            anchors={"A1": {"anchor_id": "A1"}},
        )
        self.assertEqual(sufficiency["claim_kind"], "inference")
        fake_fact = check_support(
            {"claim_id": "c3", "kind": "fact", "statement": "s", "evidence": [], "counter": []},
            anchors={},
            evidence_ok=False,
        )
        self.assertNotEqual(fake_fact["support_status"], "supported")


class SufficiencyCheckTests(unittest.TestCase):
    def test_sufficiency_levels(self):
        result = check_sufficiency(
            {"claim_id": "c4", "kind": "fact", "statement": "s", "evidence": ["A1", "A2"]},
            anchors={"A1": {"anchor_id": "A1"}, "A2": {"anchor_id": "A2"}},
        )
        self.assertIn(result["sufficiency_status"], {"sufficient", "insufficient", "disputed"})


class ClaimGroupTests(unittest.TestCase):
    def _claims(self):
        return [
            {"claim_id": "a1", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A1"]},
            {"claim_id": "a2", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A1"]},
            {"claim_id": "b1", "subject": "Beta", "period": "2026-01", "unit": "CNY", "statement": "Beta owed 20"},
            {"claim_id": "c1", "subject": "Alpha", "period": "2026-02", "unit": "CNY", "statement": "Alpha owed 30 next month"},
        ]

    def test_deterministic_prebucket_then_merge(self):
        groups = build_claim_groups(self._claims(), merge_mode="deterministic")
        subjects = {group["subject"] for group in groups}
        self.assertIn("alpha", subjects)
        alpha = next(group for group in groups if group["subject"] == "alpha")
        self.assertGreaterEqual(len(alpha["claim_ids"]), 2)

    def test_merge_noop_below_thresholds(self):
        low = build_claim_groups(
            [
                {"claim_id": "a1", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "totally different wording here"},
                {"claim_id": "a2", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "nothing alike at all"},
            ],
            merge_mode="deterministic",
            similarity_threshold=0.6,
            overlap_threshold=0.5,
        )
        self.assertEqual(len(low), 2)  # below similarity threshold -> no forced merge

    def test_split_and_aggregate_mappings(self):
        claims = [
            {"claim_id": "g1", "subject": "Gamma", "period": "2026-01", "unit": "CNY", "statement": "Gamma owed 10", "anchor_ids": ["A1"]},
            {"claim_id": "g2", "subject": "Gamma", "period": "2026-01", "unit": "CNY", "statement": "Gamma owed 10", "anchor_ids": ["A1", "A2"]},
            {"claim_id": "g3", "subject": "Gamma", "period": "2026-01", "unit": "CNY", "statement": "Gamma owed 10", "anchor_ids": ["A2"]},
        ]
        groups = build_claim_groups(claims, merge_mode="deterministic")
        self.assertEqual(len(groups), 1)
        relations = {mapping["relation"] for mapping in groups[0]["mappings"]}
        self.assertTrue(relations)
        for mapping in groups[0]["mappings"]:
            self.assertIn(mapping["relation"], {"split_of", "aggregate_of", "supports", "contradicts"})
            self.assertIn("review_status", mapping)


if __name__ == "__main__":
    unittest.main()
