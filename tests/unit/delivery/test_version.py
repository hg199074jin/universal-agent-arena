"""BA04/BA-T09/T10: decision records are versioned and conflict-aware."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.delivery.version import (
    DecisionError,
    DeliveryError,
    RunContext,
    create_decision,
    create_delivery_version,
    current_decision_version,
    supersede_delivery_version,
)


class VersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        self.context = RunContext(self.run_dir)

    def tearDown(self):
        self.tmp.cleanup()

    def test_decision_records_event_and_versions(self):
        first = create_decision(self.context, claim_id="c1", decision_type="accept", reason="ok", base_version=None)
        self.assertEqual(first["version"], 1)
        second = create_decision(self.context, claim_id="c1", decision_type="amend", reason="adjusted", base_version=1)
        self.assertEqual(second["version"], 2)
        self.assertEqual(second["previous_id"], first["decision_id"])
        self.assertEqual(current_decision_version(self.context, "c1"), 2)
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        self.assertEqual([e["kind"] for e in events].count("DECISION_RECORDED"), 2)

    def test_stale_base_version_is_rejected(self):
        create_decision(self.context, claim_id="c1", decision_type="accept", reason="ok")
        create_decision(self.context, claim_id="c1", decision_type="amend", reason="adjusted", base_version=1)
        with self.assertRaises(DecisionError) as ctx:
            create_decision(self.context, claim_id="c1", decision_type="amend", reason="x", base_version=1)
        self.assertIn("BASE_SUPERSEDED", str(ctx.exception))

    def test_wrong_base_version_conflicts(self):
        create_decision(self.context, claim_id="c1", decision_type="accept", reason="ok")
        with self.assertRaises(DecisionError) as ctx:
            create_decision(self.context, claim_id="c1", decision_type="amend", reason="x", base_version=7)
        self.assertIn("VERSION_CONFLICT", str(ctx.exception))

    def test_invalid_decision_type_rejected(self):
        with self.assertRaises(DecisionError):
            create_decision(self.context, claim_id="c1", decision_type="vote", reason="x")

    def test_delivery_version_lifecycle(self):
        record = create_delivery_version(self.context, delivery_id="d1", strategy="winner")
        self.assertEqual(record["version"], 1)
        superseded = supersede_delivery_version(self.context, delivery_id="d1", version=1, reason="operator revision")
        self.assertEqual(superseded["state"], "SUPERSEDED")
        second = create_delivery_version(self.context, delivery_id="d1", strategy="fusion")
        self.assertEqual(second["version"], 2)
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        kinds = [e["kind"] for e in events]
        self.assertIn("DELIVERY_VERSION_CREATED", kinds)
        self.assertIn("DELIVERY_VERSION_SUPERSEDED", kinds)

    def test_invalid_strategy_rejected(self):
        with self.assertRaises(DeliveryError):
            create_delivery_version(self.context, delivery_id="d2", strategy="guess")


if __name__ == "__main__":
    unittest.main()
