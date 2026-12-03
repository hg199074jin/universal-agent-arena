"""Contract schema presence/shape checks (event envelope + config compatibility
+ B-b entity schemas)."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import default_config
from arena.schema import validate_worker_result
from arena.runtime.events import append

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_DIR = ROOT / "schemas"


class EnvelopeSchemaTests(unittest.TestCase):
    def test_generated_event_contains_every_required_envelope_field(self):
        schema = json.loads((SCHEMA_DIR / "event.schema.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            stream = Path(tmp) / "events.jsonl"
            record = append(stream, "RUN_CREATED", {"task_hash": "a" * 64}, idempotency_key="k1")
        for field in schema["required"]:
            self.assertIn(field, record.event)
        self.assertEqual(record.event["schema_version"], schema["properties"]["schema_version"]["const"])
        self.assertIn(record.event["visibility"], schema["properties"]["visibility"]["enum"])


class ConfigSchemaTests(unittest.TestCase):
    def test_default_config_covers_frozen_threshold_fields(self):
        schema = json.loads((SCHEMA_DIR / "config.schema.json").read_text())
        config = default_config().to_dict()
        for field in schema["properties"]:
            self.assertIn(field, config)
        for field, expected in [
            ("event_schema_version", 1),
            ("index_schema_version", 1),
            ("log_limit_bytes", 10 * 1024 * 1024),
            ("result_limit_bytes", 8 * 1024 * 1024),
            ("log_tail_bytes", 64 * 1024),
            ("heartbeat_interval_seconds", 5),
            ("lock_timeout_seconds", 10),
            ("telemetry_retention_hours", 24),
            ("telemetry_max_bytes", 8 * 1024 * 1024),
            ("session_ttl_seconds", 3600),
            ("exchange_ttl_seconds", 60),
        ]:
            self.assertEqual(config[field], expected, field)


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
