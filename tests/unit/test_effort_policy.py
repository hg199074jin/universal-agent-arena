"""Table-driven contracts for the pure effort-downgrade policy."""
import unittest

from arena.config import ConfigError, config_from_dict
from arena.strategy.effort_policy import plan_effort_downgrade, supported_efforts


class EffortPolicyTests(unittest.TestCase):
    def test_business_mode_requires_explicit_authorization(self):
        with self.assertRaises(ConfigError):
            config_from_dict({"effort_downgrade": {"mode": "business", "authorized": False}})

    def test_more_than_one_auto_downgrade_is_rejected(self):
        with self.assertRaises(ConfigError):
            config_from_dict({
                "effort_downgrade": {
                    "mode": "business",
                    "authorized": True,
                    "max_auto_downgrades": 2,
                }
            })

    def setUp(self):
        self.base = {
            "model": "stepfun/step-5",
            "current_effort": "high",
            "failure_reason": "reasoning_timeout",
            "failure_evidence": {"log_ref": "synthetic-timeout-1"},
            "prior_downgrades": 0,
            "authorized": True,
            "budget_ok": True,
        }

    def plan(self, **overrides):
        values = dict(self.base)
        values.update(overrides)
        return plan_effort_downgrade(**values)

    def test_allowed_reasoning_reasons_plan_next_supported_effort(self):
        for reason in (
            "reasoning_timeout",
            "reasoning_token_cap",
            "reasoning_budget_cap",
        ):
            with self.subTest(reason=reason):
                plan = self.plan(failure_reason=reason)
                self.assertEqual(plan["status"], "planned")
                self.assertEqual(plan["from_effort"], "high")
                self.assertEqual(plan["to_effort"], "medium")
                self.assertEqual(plan["reason"], reason)

    def test_glm54_high_downgrades_directly_to_low_never_medium(self):
        for model in (
            "zhipu/glm-5.4",
            "magpie/zhipu/glm-5.4",
            "ZHIPU/GLM_5.4",
        ):
            with self.subTest(model=model):
                self.assertEqual(supported_efforts(model), ("low", "high"))
                plan = self.plan(model=model)
                self.assertEqual(plan["status"], "planned")
                self.assertEqual(plan["to_effort"], "low")
                self.assertNotEqual(plan["to_effort"], "medium")

    def test_non_high_effort_is_refused(self):
        for effort in ("low", "medium", "xhigh", "HIGH", "", None):
            with self.subTest(effort=effort):
                result = self.plan(current_effort=effort)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "not_high_effort")

    def test_non_reasoning_or_unknown_reasons_are_refused(self):
        for reason in (
            "timeout",
            "authentication_failed",
            "permission_denied",
            "process_failed",
            "reasoning_timeout ",
            "",
            None,
        ):
            with self.subTest(reason=reason):
                result = self.plan(failure_reason=reason)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "unsupported_reason")

    def test_missing_or_empty_evidence_is_refused(self):
        for evidence in (None, "", "   ", {}, [], (), set(), frozenset(), 0, True):
            with self.subTest(evidence=evidence):
                result = self.plan(failure_evidence=evidence)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "missing_evidence")

    def test_second_or_invalid_prior_downgrade_is_refused(self):
        for prior in (1, 2, -1, True, False, 0.0, "0", None):
            with self.subTest(prior=prior):
                result = self.plan(prior_downgrades=prior)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "already_downgraded")

    def test_missing_authorization_is_refused(self):
        for authorized in (False, None, 1, "true"):
            with self.subTest(authorized=authorized):
                result = self.plan(authorized=authorized)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "not_authorized")

    def test_unavailable_budget_is_refused(self):
        for budget_ok in (False, None, 1, "true"):
            with self.subTest(budget_ok=budget_ok):
                result = self.plan(budget_ok=budget_ok)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "budget_not_ok")

    def test_invalid_model_is_refused(self):
        for model in (None, "", "   ", 123):
            with self.subTest(model=model):
                result = self.plan(model=model)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "invalid_model")

    def test_unknown_model_capability_is_refused(self):
        for model in ("vendor/unknown-model", "vendor/glm-5.4-unknown", "magpie/foo/glm-5.4"):
            with self.subTest(model=model):
                result = self.plan(model=model)
                self.assertEqual(result["status"], "refused")
                self.assertEqual(result["reason"], "unknown_capability")

    def test_generic_model_uses_fixed_next_supported_tier(self):
        self.assertEqual(supported_efforts("stepfun/step-5"), ("low", "medium", "high"))
        self.assertEqual(self.plan(model="stepfun/step-5")["to_effort"], "medium")


if __name__ == "__main__":
    unittest.main()
