"""Contract schema presence/shape checks (event envelope + config compatibility)."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import default_config
from arena.runtime.events import append

ROOT = Path(__file__).resolve().parents[2]


class EnvelopeSchemaTests(unittest.TestCase):
    def test_generated_event_contains_every_required_envelope_field(self):
        schema = json.loads((ROOT / "schemas" / "event.schema.json").read_text())
        with tempfile.TemporaryDirectory() as tmp:
            stream = Path(tmp) / "events.jsonl"
            record = append(stream, "RUN_CREATED", {"task_hash": "a" * 64}, idempotency_key="k1")
        for field in schema["required"]:
            self.assertIn(field, record.event)
        self.assertEqual(record.event["schema_version"], schema["properties"]["schema_version"]["const"])
        self.assertIn(record.event["visibility"], schema["properties"]["visibility"]["enum"])


class ConfigSchemaTests(unittest.TestCase):
    def test_default_config_covers_frozen_threshold_fields(self):
        schema = json.loads((ROOT / "schemas" / "config.schema.json").read_text())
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


if __name__ == "__main__":
    unittest.main()
