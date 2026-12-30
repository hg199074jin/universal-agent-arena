"""CR-018: a cited approval record ALWAYS contradicts the approval-absence claim.

The documentation-gap branch used to run FIRST, so a hedged statement ("C01
无审批记录，资料未见，不足以认定") that CITED an anchor saying "C01 审批通过" was
auto-promoted to decisive SUPPORTED — the exact opposite of what its own
cited evidence shows. The contradiction check must win unconditionally, and a
hedged claim without a contradiction must stay non-decisive (left to the
evaluator), never keyword-promoted to SUPPORTED.
"""
import unittest

from arena.review.support import (
    CONTRADICTED,
    INSUFFICIENT,
    SUPPORTED,
    UNRESOLVED,
    _approval_rule,
    evaluate_support,
)


def _anchors(*texts: str) -> dict:
    return {
        f"A{index}": {"excerpt_or_value": text}
        for index, text in enumerate(texts)
    }


def _claim(statement: str, *anchor_ids: str) -> dict:
    return {
        "claim_id": "c1",
        "statement": statement,
        "evidence_refs": [{"anchor_id": anchor_id} for anchor_id in anchor_ids],
    }


class ApprovalContradictionTests(unittest.TestCase):
    def test_hedged_claim_citing_an_approval_record_is_contradicted(self):
        anchors = _anchors("C01 审批通过，批准人张三。")
        claim = _claim("C01 无审批记录，资料未见，不足以认定未经审批。", "A0")
        outcome = _approval_rule(claim, anchors)
        self.assertIsNotNone(outcome)
        self.assertEqual(outcome["support_status"], CONTRADICTED)
        self.assertEqual(outcome["sufficiency_status"], INSUFFICIENT)
        self.assertTrue(outcome["decisive"])

    def test_contradiction_wins_over_hedge_in_the_combined_verdict(self):
        anchors = _anchors("C01 已审批，同意支付。")
        claim = _claim("C01 未见审批记录，不足以认定实际未经审批。", "A0")
        verdict = evaluate_support(
            claim, anchors, files=[],
            evaluator_verdict={"support": SUPPORTED, "sufficiency": "sufficient"},
        )
        self.assertEqual(verdict["support_status"], CONTRADICTED)
        self.assertEqual(verdict["sufficiency_status"], INSUFFICIENT)

    def test_hedged_claim_without_contradiction_is_not_keyword_promoted(self):
        anchors = _anchors("已提供资料中没有 C04 的审批记录；不能据此认定实际未经审批。")
        claim = _claim("C04 未见审批记录，不足以认定实际未经审批。", "A0")
        outcome = _approval_rule(claim, anchors)
        self.assertIsNone(outcome, "a hedged claim must stay with the evaluator, not be keyword-promoted")
        # With no evaluator, the claim cannot become decisive SUPPORTED.
        verdict = evaluate_support(claim, anchors, files=[], evaluator_verdict=None)
        self.assertNotEqual(verdict["support_status"], SUPPORTED)
        self.assertEqual(verdict["support_status"], UNRESOLVED)

    def test_unhedged_absence_stays_a_hard_epistemic_limit(self):
        anchors = _anchors("已提供资料中没有 C04 的审批记录。")
        claim = _claim("C04 确定从未审批。", "A0")
        outcome = _approval_rule(claim, anchors)
        self.assertIsNotNone(outcome)
        self.assertEqual(outcome["support_status"], UNRESOLVED)
        self.assertFalse(outcome["decisive"])
        self.assertEqual(outcome["force_support"], UNRESOLVED)

    def test_unhedged_absence_citing_an_approval_record_is_contradicted(self):
        anchors = _anchors("C02 审批通过，批准人李四。")
        claim = _claim("C02 确定从未审批。", "A0")
        outcome = _approval_rule(claim, anchors)
        self.assertEqual(outcome["support_status"], CONTRADICTED)

    def test_statement_without_approval_marker_is_not_governed(self):
        self.assertIsNone(_approval_rule(_claim("C01 单次支付 5000.00 元。"), _anchors("C01 审批通过")))


if __name__ == "__main__":
    unittest.main()
