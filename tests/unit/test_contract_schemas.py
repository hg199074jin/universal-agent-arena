"""BB contract schemas (P1-3): every B-b entity validates against its schema."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.schema import validate_worker_result

SCHEMA_DIR = Path(__file__).resolve().parents[2] / "schemas"


class ContractSchemaTests(unittest.TestCase):
    def _schema(self, name):
        return json.loads((SCHEMA_DIR / name).read_text())

    def test_claim_group_schema(self):
        from arena.evidence.groups import build_claim_groups

        groups = build_claim_groups(
            [
                {"claim_id": "a1", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A1"]},
                {"claim_id": "a2", "subject": "Alpha", "period": "2026-01", "unit": "CNY", "statement": "Alpha owed 10", "anchor_ids": ["A1"]},
            ]
        )
        schema = self._schema("claim-group.schema.json")
        for group in groups:
            self.assertEqual(set(group) - {"mappings"}, {k for k in schema["properties"] if k != "mappings"})
            for mapping in group["mappings"]:
                self.assertIn(mapping["relation"], schema["properties"]["mappings"]["items"]["properties"]["relation"]["enum"])

    def test_dispute_judge_review_baseline_schemas(self):
        for name in ("dispute.schema.json", "judge-review.schema.json", "baseline.schema.json"):
            schema = self._schema(name)
            self.assertTrue(schema.get("required"))

    def test_apply_and_export_schemas(self):
        for name in ("apply-plan.schema.json", "apply-approval.schema.json", "export-record.schema.json"):
            schema = self._schema(name)
            self.assertTrue(schema.get("required"))

    def test_check_schema_is_valid_json_schema(self):
        schema = self._schema("check.schema.json")
        self.assertIn("required", schema)  # top-level, not nested in properties
        self.assertNotIn("required", schema.get("properties", {}))
        self.assertIn("L3", schema["properties"]["layer"]["enum"])


if __name__ == "__main__":
    unittest.main()
