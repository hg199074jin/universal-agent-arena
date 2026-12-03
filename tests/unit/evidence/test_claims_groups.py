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
    def test_sufficiency_levels_are_exact(self):
        sufficient = check_sufficiency(
            {"claim_id": "c4", "kind": "fact", "statement": "s", "evidence": ["A1", "A2"]},
            anchors={"A1": {"anchor_id": "A1"}, "A2": {"anchor_id": "A2"}},
        )
        self.assertEqual(sufficient["sufficiency_status"], "sufficient")
        no_evidence = check_sufficiency(
            {"claim_id": "c5", "kind": "fact", "statement": "s", "evidence": []},
            anchors={},
        )
        self.assertEqual(no_evidence["sufficiency_status"], "insufficient")
        counter = check_sufficiency(
            {"claim_id": "c6", "kind": "fact", "statement": "s", "evidence": ["A1"], "counter": ["A2"]},
            anchors={"A1": {"anchor_id": "A1"}, "A2": {"anchor_id": "A2"}},
        )
        self.assertEqual(counter["sufficiency_status"], "disputed")

    def test_inference_without_corroboration_is_insufficient(self):
        result = check_sufficiency(
            {"claim_id": "c7", "kind": "inference", "statement": "s", "evidence": ["A1"]},
            anchors={"A1": {"anchor_id": "A1"}},
        )
        self.assertEqual(result["sufficiency_status"], "insufficient")

    def test_sufficiency_persists_evidence_refs(self):
        # Round-3 P1-2: L4 records must carry the cited refs like L3 does,
        # otherwise the review projection shows empty refs for L4 items.
        result = check_sufficiency(
            {"claim_id": "c8", "kind": "fact", "statement": "s", "evidence": ["A1"]},
            anchors={"A1": {"anchor_id": "A1"}},
        )
        self.assertEqual(result["evidence_refs"], ["A1"])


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
        alpha = next(group for group in groups if "a1" in group["claim_ids"])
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

    def test_anchor_overlap_is_jaccard_not_inverted(self):
        shared = build_claim_groups(
            [
                {"claim_id": "a1", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A1"]},
                {"claim_id": "a2", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A1"]},
            ],
        )
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]["anchor_overlap"], 1.0)  # identical anchors
        disjoint = build_claim_groups(
            [
                {"claim_id": "a1", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A1"]},
                {"claim_id": "a2", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A2"]},
            ],
        )
        self.assertEqual(len(disjoint), 2)  # disjoint anchors -> no forced merge
        for group in disjoint:
            self.assertEqual(group["anchor_overlap"], 1.0)  # singleton Jaccard = 1.0

    def test_amount_conflicting_claims_are_separate_groups(self):
        groups = build_claim_groups(
            [
                {"claim_id": "a1", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "amount": 10, "anchor_ids": ["A1"]},
                {"claim_id": "a2", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 20", "amount": 20, "anchor_ids": ["A1"]},
            ],
        )
        self.assertEqual(len(groups), 2)
        self.assertEqual({group["claim_ids"][0] for group in groups}, {"a1", "a2"})

    def test_below_threshold_splits_have_distinct_group_ids(self):
        groups = build_claim_groups(
            [
                {"claim_id": "a1", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "totally different wording here", "anchor_ids": ["A1"]},
                {"claim_id": "a2", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "nothing alike at all", "anchor_ids": ["A1"]},
            ],
        )
        ids = {group["group_id"] for group in groups}
        self.assertEqual(len(ids), 2)  # no collisions between split groups

    def test_inference_reading_guard_rejects_fake_facts(self):
        fake_fact = check_support(
            {"claim_id": "c9", "kind": "fact", "statement": "losses likely doubled", "evidence": ["A1"]},
            anchors={"A1": {"anchor_id": "A1"}},
            evidence_ok=True,
        )
        self.assertEqual(fake_fact["support_status"], "contradicted")
        honest = check_support(
            {"claim_id": "c10", "kind": "fact", "statement": "losses doubled", "evidence": ["A1"]},
            anchors={"A1": {"anchor_id": "A1"}},
            evidence_ok=True,
        )
        self.assertEqual(honest["support_status"], "supported")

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
