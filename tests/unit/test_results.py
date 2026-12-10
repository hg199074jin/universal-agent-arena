import json
import tempfile
import unittest
from pathlib import Path

from arena.manifest import create_run
from arena.results import ParsedResult, determine_quorum, parse_worker_result


def valid_result():
    return {
        "schema_version": "1.0",
        "summary": "A supported finding.",
        "findings": [],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }


class ResultParsingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.snapshot = self.run.run_dir / "workers/claude/snapshot"
        self.snapshot.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def parse(self, final_message=""):
        return parse_worker_result(self.run, "claude", Path("schemas/worker-result.schema.json"), final_message)

    def test_valid_file_is_authoritative(self):
        (self.snapshot / "result.json").write_text(json.dumps(valid_result()))
        (self.snapshot / "report.md").write_text("A supported finding.\n")
        parsed = self.parse('{"schema_version":"1.0","summary":"wrong","findings":[],"assumptions":[],"unresolved_questions":[],"recommendations":[]}')
        self.assertTrue(parsed.schema_valid)
        self.assertFalse(parsed.parse_degraded)
        self.assertEqual(parsed.result["summary"], "A supported finding.")
        self.assertFalse(parsed.report_conflict)

    def test_missing_file_uses_complete_final_json(self):
        parsed = self.parse(json.dumps(valid_result()))
        self.assertTrue(parsed.schema_valid)
        self.assertTrue(parsed.parse_degraded)
        self.assertEqual(parsed.parse_status, "final_json")

    def test_invalid_file_uses_unique_fenced_json(self):
        (self.snapshot / "result.json").write_text("not json")
        parsed = self.parse("Here is the result:\n```json\n" + json.dumps(valid_result()) + "\n```")
        self.assertTrue(parsed.schema_valid)
        self.assertTrue(parsed.parse_degraded)
        self.assertEqual(parsed.file_error, "invalid_json")

    def test_text_only_fallback_is_not_schema_valid(self):
        parsed = self.parse("I found something but did not return JSON.")
        self.assertFalse(parsed.schema_valid)
        self.assertTrue(parsed.unstructured_fallback)
        self.assertEqual(parsed.parse_status, "unstructured_fallback")

    def test_no_result_is_no_usable_result(self):
        parsed = self.parse("")
        self.assertFalse(parsed.schema_valid)
        self.assertEqual(parsed.parse_status, "no_usable_result")

    def test_report_conflict_is_recorded_but_json_wins(self):
        (self.snapshot / "result.json").write_text(json.dumps(valid_result()))
        (self.snapshot / "report.md").write_text("A completely different claim.\n")
        parsed = self.parse("")
        self.assertTrue(parsed.report_conflict)
        self.assertEqual(parsed.result["summary"], "A supported finding.")

    def test_build_result_requires_changed_files_and_tests(self):
        self.run.manifest["workspace_type"] = "Build"
        (self.snapshot / "result.json").write_text(json.dumps(valid_result()))
        parsed = self.parse("")
        self.assertFalse(parsed.schema_valid)
        self.assertTrue(any("changed_files" in error or "tests" in error for error in parsed.errors))

    def test_quorum_thresholds(self):
        self.assertEqual(determine_quorum(0, 4)["status"], "FAILED_NO_VALID_CANDIDATE")
        self.assertEqual(determine_quorum(1, 4)["status"], "DEGRADED_SINGLE_CANDIDATE")
        ready = determine_quorum(2, 4)
        self.assertEqual(ready["status"], "READY_FOR_JUDGE")
        self.assertTrue(ready["partial_quorum"])
        self.assertFalse(determine_quorum(4, 4)["partial_quorum"])


if __name__ == "__main__":
    unittest.main()


class BuildSnapshotParsingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Build")
        self.snapshot = self.run.run_dir / "workers/claude/snapshot"
        self.snapshot.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_result_under_output_is_found(self):
        (self.snapshot / "output").mkdir()
        result = valid_result()
        result["changed_files"] = []
        result["tests"] = {"summary": "unit tests", "commands": ["python3 -m unittest"], "self_reported": True}
        (self.snapshot / "output/result.json").write_text(json.dumps(result))
        parsed = parse_worker_result(self.run, "claude", Path("schemas/worker-result.schema.json"))
        self.assertTrue(parsed.schema_valid, parsed.errors)
        self.assertEqual(parsed.parse_status, "file")


class ResultLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.snapshot = self.run.run_dir / "workers/claude/snapshot"
        self.snapshot.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_oversize_result_is_rejected_before_validation(self):
        from unittest.mock import patch

        from arena import results as results_mod

        (self.snapshot / "result.json").write_text(json.dumps(valid_result()))
        with patch.object(results_mod, "RESULT_LIMIT_BYTES", 64):
            parsed = parse_worker_result(self.run, "claude", Path("schemas/worker-result.schema.json"))
        self.assertFalse(parsed.schema_valid)
        self.assertTrue(any("result_too_large" in error for error in parsed.errors))

    def test_excessive_json_depth_is_rejected(self):
        from unittest.mock import patch

        from arena import results as results_mod

        deep = {"a": None}
        cursor = deep
        for _ in range(10):
            cursor["a"] = {"a": None}
            cursor = cursor["a"]
        result = valid_result()
        result["assumptions"] = [deep]
        (self.snapshot / "result.json").write_text(json.dumps(result))
        with patch.object(results_mod, "MAX_JSON_DEPTH", 4):
            parsed = parse_worker_result(self.run, "claude", Path("schemas/worker-result.schema.json"))
        self.assertFalse(parsed.schema_valid)
        self.assertTrue(any("json_too_deep" in error for error in parsed.errors))
