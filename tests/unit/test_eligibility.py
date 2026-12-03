"""T01: single eligibility function — every upstream failure vetoes independently."""
import unittest

from arena.eligibility import worker_eligible


def eligible(**overrides):
    facts = dict(
        status="SUCCESS",
        schema_valid=True,
        verification_status="NOT_VERIFIED",
        cleanup_verified=True,
        integrity_ok=True,
        workspace_type="Document",
    )
    facts.update(overrides)
    return worker_eligible(**facts)


class EligibilityTests(unittest.TestCase):
    def test_document_success_without_acceptance_is_eligible(self):
        result = eligible()
        self.assertTrue(result["eligible"], result)
        self.assertEqual(result["reasons"], [])

    def test_build_requires_passed_independent_acceptance(self):
        result = eligible(workspace_type="Build", verification_status="NOT_VERIFIED")
        self.assertFalse(result["eligible"])
        self.assertIn("BUILD_ACCEPTANCE_NOT_PASSED", result["reasons"])
        result = eligible(workspace_type="Build", verification_status="PASSED")
        self.assertTrue(result["eligible"], result)

    def test_cleanup_uncertainty_vetoes_valid_json(self):
        for value in (False, None):
            result = eligible(cleanup_verified=value)
            self.assertFalse(result["eligible"])
            self.assertIn("CLEANUP_UNCERTAIN", result["reasons"])

    def test_process_failure_vetoes_valid_json(self):
        for status in ("FAILED", "TIMEOUT", "BLOCKED", "MISSING", "CANCELLED", None):
            result = eligible(status=status)
            self.assertFalse(result["eligible"])
            self.assertIn("PROCESS_NOT_SUCCESS", result["reasons"])

    def test_schema_and_integrity_and_verification_vetoes(self):
        self.assertIn("SCHEMA_INVALID", eligible(schema_valid=False)["reasons"])
        self.assertIn("INTEGRITY_FAILED", eligible(integrity_ok=False)["reasons"])
        for status in ("FAILED", "TIMEOUT", "ERROR", "INTEGRITY_FAILED"):
            result = eligible(verification_status=status)
            self.assertFalse(result["eligible"])
            self.assertIn("VERIFICATION_FAILED", result["reasons"])

    def test_multiple_failures_are_all_reported(self):
        result = eligible(status="FAILED", schema_valid=False, cleanup_verified=False, integrity_ok=False)
        self.assertFalse(result["eligible"])
        for reason in ("PROCESS_NOT_SUCCESS", "SCHEMA_INVALID", "CLEANUP_UNCERTAIN", "INTEGRITY_FAILED"):
            self.assertIn(reason, result["reasons"])


if __name__ == "__main__":
    unittest.main()
