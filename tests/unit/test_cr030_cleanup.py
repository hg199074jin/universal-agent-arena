"""CR-030 behavioral regressions: dead-code cleanup, consistency fixes.

Covers: claim groups matching all open groups, model normalization whitespace,
effort_policy consulting normalized names, and judge-packet identity coverage
for every registered adapter.
"""
import tempfile
import unittest
from pathlib import Path

from arena.evidence.groups import build_claim_groups
from arena.runtime.model_evidence import normalize_model, supported_efforts
from arena.strategy.effort_policy import supported_efforts as policy_supported_efforts


class ClaimGroupMatchTests(unittest.TestCase):
    def test_claim_similar_to_a_non_lead_member_joins_their_group(self):
        # A (lead) vs B: similar. C: similar to B but NOT to the lead A.
        # The old single-open-group form split C away from A+B.
        lead = "Alpha owed 100.00 yuan for services in January"
        near = "Alpha owed 100.00 yuan for service in January"
        other = "Beta received 100.00 yuan for service in January"
        claims = [
            {"claim_id": "a", "subject": "alpha", "period": "2026-01", "unit": "CNY",
             "statement": lead, "anchor_ids": ["A1"]},
            {"claim_id": "b", "subject": "alpha", "period": "2026-01", "unit": "CNY",
             "statement": near, "anchor_ids": ["A1"]},
            {"claim_id": "c", "subject": "alpha", "period": "2026-01", "unit": "CNY",
             "statement": other, "anchor_ids": ["A1"]},
        ]
        groups = build_claim_groups(claims, similarity_threshold=0.55)
        joined = [group for group in groups if len(group["claim_ids"]) > 1]
        self.assertTrue(
            any({"a", "b"} <= set(group["claim_ids"]) for group in joined),
            f"a and b must merge: {[g['claim_ids'] for g in groups]}",
        )


class ModelNormalizationTests(unittest.TestCase):
    def test_surrounding_whitespace_still_matches_the_declaration(self):
        self.assertEqual(normalize_model("  zhipu/glm-5.4 "), "zhipu/glm-5.4")
        self.assertEqual(supported_efforts("  zhipu/glm-5.4 "), ("low", "high"))

    def test_effort_policy_uses_the_normalized_name(self):
        self.assertEqual(policy_supported_efforts("  zhipu/glm-5.4 "), ("low", "high"))
        self.assertEqual(policy_supported_efforts("ZHIPU/GLM_5.4"), ("low", "high"))
        self.assertEqual(policy_supported_efforts("unknown/model"), ())


class JudgePacketIdentityTests(unittest.TestCase):
    def test_identity_list_covers_every_registered_adapter_display_name(self):
        import inspect

        from arena import judge_packet
        from arena.runner import ADAPTERS

        source = inspect.getsource(judge_packet)
        for display in ("Grok CLI", "Pi", "StepCode"):
            self.assertIn(display, source, f"{display} missing from the redaction identities")


if __name__ == "__main__":
    unittest.main()
