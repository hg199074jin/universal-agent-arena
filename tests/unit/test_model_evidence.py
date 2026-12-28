import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from arena.config import AgentConfig, config_from_dict, default_config
from arena.adapters.base import Envelope
from arena.preflight import PreflightError, run_contract_preflight
from arena.runtime.model_evidence import verify_model_evidence
from arena.runner import _apply_attempt_model_evidence


class ModelEvidenceTests(unittest.TestCase):
    def test_verified_same_model_and_effort(self):
        result = verify_model_evidence(
            {"model": "magpie/zhipu/glm-5.4", "effort": "low"},
            {"model": "zhipu/glm-5.4", "effort": "low"},
        )
        self.assertEqual(result["status"], "verified")
        self.assertTrue(result["strict_rank_eligible"])

    def test_unknown_observed_effort_is_not_strict_rank_eligible(self):
        result = verify_model_evidence(
            {"model": "zhipu/glm-5.4", "effort": "low"},
            {"model": "zhipu/glm-5.4", "effort": None},
        )
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(result["strict_rank_eligible"])

    def test_effort_drift_is_mismatch(self):
        result = verify_model_evidence(
            {"model": "zhipu/glm-5.4", "effort": "medium"},
            {"model": "zhipu/glm-5.4", "effort": "high"},
        )
        self.assertEqual(result["status"], "mismatch")
        self.assertIn("observed_effort_mismatch", result["reasons"])
        self.assertFalse(result["strict_rank_eligible"])

    def test_downgraded_candidate_is_not_strict_rank_eligible(self):
        result = verify_model_evidence(
            {"model": "zhipu/glm-5.4", "effort": "low"},
            {"model": "zhipu/glm-5.4", "effort": "low"},
            downgraded=True,
        )
        self.assertEqual(result["status"], "verified")
        self.assertFalse(result["strict_rank_eligible"])
        self.assertTrue(result["business_usable"])

    def test_cli_reported_effort_is_not_server_observed(self):
        worker = {"model_evidence": {"requested": {"model": "zhipu/glm-5.4", "effort": "low"}}}
        envelope = Envelope(status="SUCCESS", model="zhipu/glm-5.4", provider="magpie", effort="low")
        with TemporaryDirectory() as tmp:
            _apply_attempt_model_evidence(worker, envelope, Path(tmp))
        self.assertIsNone(worker["model_evidence"]["observed"]["effort"])
        self.assertEqual(worker["model_evidence"]["observed"]["reported_effort"], "low")
        self.assertFalse(worker["model_evidence"]["verification"]["strict_rank_eligible"])


class ContractPreflightTests(unittest.TestCase):
    def test_glm_medium_is_rejected_before_launch(self):
        config = config_from_dict({
            "agents": {"pi": {"model": "magpie/zhipu/glm-5.4", "effort": "medium"}}
        })
        with self.assertRaises(PreflightError) as ctx:
            run_contract_preflight(config)
        self.assertIn("unsupported", ctx.exception.report["pi"]["detail"])

    def test_effort_without_model_is_rejected(self):
        config = default_config()
        config.agents = {"claude": AgentConfig(effort="high")}
        with self.assertRaises(PreflightError):
            run_contract_preflight(config)

    def test_unknown_model_capability_is_reported_unknown(self):
        config = config_from_dict({
            "agents": {"pi": {"model": "magpie/unknown/model", "effort": "high"}}
        })
        report = run_contract_preflight(config)
        self.assertEqual(report["pi"]["status"], "unknown")


if __name__ == "__main__":
    unittest.main()
