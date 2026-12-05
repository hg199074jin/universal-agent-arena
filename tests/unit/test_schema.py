import copy
import json
import unittest
from pathlib import Path

from arena.schema import SchemaError, load_worker_schema, validate_worker_result


class WorkerSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = load_worker_schema(Path("schemas/worker-result.schema.json"))

    def valid_result(self):
        return {
            "schema_version": "1.0",
            "summary": "Smoke summary",
            "findings": [
                {
                    "finding_id": "F-1",
                    "statement": "Contract lacks a payment milestone.",
                    "kind": "risk",
                    "evidence_refs": [
                        {
                            "relative_path": "input/contract.md",
                            "locator": "section 3",
                            "excerpt_or_value": "No payment milestone is stated.",
                        }
                    ],
                    "reasoning": "The clause defines delivery but not payment timing.",
                    "counter_evidence": [],
                    "limitations": ["Only the supplied excerpt was reviewed."],
                    "severity": "important",
                    "confidence": 0.8,
                    "follow_up": "Request the full payment schedule.",
                }
            ],
            "assumptions": [],
            "unresolved_questions": [],
            "recommendations": [],
        }

    def test_valid_document_result_passes(self):
        validate_worker_result(self.valid_result(), self.schema)

    def test_missing_required_field_fails(self):
        result = self.valid_result()
        del result["summary"]
        with self.assertRaises(SchemaError):
            validate_worker_result(result, self.schema)

    def test_wrong_type_fails(self):
        result = self.valid_result()
        result["findings"] = "not-a-list"
        with self.assertRaises(SchemaError):
            validate_worker_result(result, self.schema)

    def test_additional_property_fails(self):
        result = self.valid_result()
        result["unexpected"] = True
        with self.assertRaises(SchemaError):
            validate_worker_result(result, self.schema)

    def test_absolute_and_parent_paths_fail(self):
        for bad_path in ["/etc/passwd", "../outside.md", "input/../../outside.md"]:
            result = self.valid_result()
            result["findings"][0]["evidence_refs"][0]["relative_path"] = bad_path
            with self.assertRaises(SchemaError):
                validate_worker_result(result, self.schema)

    def test_unknown_schema_keyword_is_rejected(self):
        # F19: this validator implements a CLOSED subset of JSON Schema. A
        # keyword it does not implement must be rejected, never silently
        # ignored — ignoring `oneOf` would check only the parts it understood
        # and call the result valid (fail open). `pattern` used to stand in
        # here, but it is now implemented, so the example must be a keyword
        # this validator genuinely does not support.
        schema = copy.deepcopy(self.schema)
        schema["properties"]["summary"]["oneOf"] = [{"type": "string"}]
        with self.assertRaises(SchemaError):
            validate_worker_result(self.valid_result(), schema)

    def test_oversize_summary_rejected_by_max_bytes(self):
        result = self.valid_result()
        result["summary"] = "x" * (1024 * 1024 + 1)
        with self.assertRaises(SchemaError):
            validate_worker_result(result, self.schema)

    def test_changed_files_path_escape_rejected(self):
        result = self.valid_result()
        result["changed_files"] = ["src/ok.py"]
        validate_worker_result(result, self.schema)  # relative path accepted
        for bad in ["../evil.py", "/abs/evil.py", "src/../../evil.py", "C:/evil.py", "src\\evil.py"]:
            result["changed_files"] = [bad]
            with self.assertRaises(SchemaError):
                validate_worker_result(result, self.schema)

    def test_schema_file_is_json(self):
        self.assertIsInstance(json.loads(Path("schemas/worker-result.schema.json").read_text()), dict)


if __name__ == "__main__":
    unittest.main()
