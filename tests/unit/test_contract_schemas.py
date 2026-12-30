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
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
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

    def test_every_shipped_schema_is_usable_by_this_validator(self):
        """F19: a schema the repo's own validator cannot walk is not a contract.

        ``judge-review.schema.json`` used ``"type": ["string", "null"]`` while
        ``arena.schema._validate`` assumed a bare type string, so the validator
        crashed on the repo's own contract. Nothing enforced these files, which
        is how records drifted away from them unnoticed.
        """
        from arena.schema import _check_keywords

        for path in sorted(SCHEMA_DIR.glob("*.json")):
            with self.subTest(schema=path.name):
                schema = json.loads(path.read_text())
                _check_keywords(schema, "$")
                # A union must be a non-empty list of known type names; the
                # validator rejects anything else, so prove it accepts this one.
                self._assert_types_are_known(schema, "$")

    def _assert_types_are_known(self, node, path):
        from arena.schema import _TYPE_CHECKS

        if not isinstance(node, dict):
            return
        declared = node.get("type")
        if declared is not None:
            names = declared if isinstance(declared, list) else [declared]
            self.assertTrue(names, f"{path} declares an empty type union")
            for name in names:
                self.assertIn(name, _TYPE_CHECKS, f"{path} declares an unknown type {name!r}")
        for key, child in (node.get("properties") or {}).items():
            self._assert_types_are_known(child, f"{path}.properties.{key}")
        if "items" in node:
            self._assert_types_are_known(node["items"], f"{path}.items")


class EmittedRecordMatchesSchemaTests(unittest.TestCase):
    """F19: the schemas must describe the records the code actually writes.

    Every schema in ``schemas/`` was unenforceable — the validator crashed on
    a type union, so nothing ever compared a record to its contract. Records
    drifted for months: ``baseline`` required a string candidate_hash that
    production sets to null, ``judge-review`` forbade six fields its writer
    emitted, ``decision`` and ``delivery`` omitted fields added later. This
    test writes real records through the production producers and validates
    each against its published schema, so the drift cannot silently return.
    """

    def _schema(self, name):
        return json.loads((SCHEMA_DIR / name).read_text())

    def _run_with_claim(self):
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        run_dir = Path(tmp.name) / "run"
        run_dir.mkdir(parents=True)
        (run_dir / "evidence").mkdir()
        (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
            "A1": {
                "anchor_id": "A1",
                "file_id": "F1",
                "content_hash": "1" * 64,
                "excerpt_or_value": "Payment due within 30 days.",
                "locator_payload": {"path": "notes.md", "kind": "md"},
            }
        }))
        workers = run_dir / "workers" / "claude"
        workers.mkdir(parents=True)
        (workers / "result.json").write_text(json.dumps({"findings": [
            {
                "claim_id": "c1",
                "statement": "Payment is due within 30 days.",
                "evidence_refs": [
                    {"anchor_id": "A1", "excerpt_or_value": "Payment due within 30 days."}
                ],
                "kind": "fact",
            },
            {"finding_id": "F-2", "statement": "An unsupported reading.", "evidence_refs": []},
        ]}))
        judge = run_dir / "judge"
        judge.mkdir()
        (judge / "verdict.md").write_text("# Verdict\n")
        (judge / "scorecard.json").write_text(json.dumps({"winner_slot": "A"}))
        return run_dir

    @staticmethod
    def _evidenced_claim(snapshot):
        """The claim that carries a resolving anchor.

        Claims are ordered by id, and the fixture's unsupported claim sorts
        first, so selecting by position would ask for a delivery of a claim
        that legitimately cannot be delivered (F16).
        """
        return next(claim for claim in snapshot["claims"] if claim["evidence_refs"])

    def test_a_frozen_claim_satisfies_the_claim_schema(self):
        from arena.review.claims import snapshot_v1
        from arena.schema import _validate

        snapshot = snapshot_v1(self._run_with_claim())
        self.assertTrue(snapshot["claims"])
        schema = self._schema("claim.schema.json")
        for claim in snapshot["claims"]:
            with self.subTest(claim=claim["claim_id"]):
                _validate(claim, schema, "$")

    def test_a_production_baseline_satisfies_the_baseline_schema(self):
        from arena.review.baseline import freeze_baseline
        from arena.review.rubric import build_rubric
        from arena.schema import _validate

        run_dir = self._run_with_claim()
        record = freeze_baseline(run_dir, rubric=build_rubric("Document"))
        _validate(record, self._schema("baseline.schema.json"), "$")

    def test_a_recorded_judge_review_satisfies_the_judge_review_schema(self):
        from arena.review.baseline import freeze_baseline, judge_review
        from arena.review.rubric import build_rubric
        from arena.schema import _validate

        run_dir = self._run_with_claim()
        freeze_baseline(run_dir, rubric=build_rubric("Document"))
        scored = judge_review(
            run_dir, role="rule", order_seed=1, candidate_hash="c" * 64,
            scores={"accuracy": 80, "completeness": 70, "evidence": 75,
                    "safety": 90, "clarity": 85},
            score_source="test_fixture",
        )
        unscored = judge_review(run_dir, role="red_team", order_seed=2, candidate_hash="c" * 64)
        schema = self._schema("judge-review.schema.json")
        _validate(scored, schema, "$")
        _validate(unscored, schema, "$")

    def test_an_operator_decision_satisfies_the_decision_schema(self):
        from arena.delivery.version import RunContext, create_decision
        from arena.review.claims import snapshot_v1
        from arena.schema import _validate

        run_dir = self._run_with_claim()
        snapshot = snapshot_v1(run_dir)
        decision = create_decision(
            RunContext(run_dir),
            claim_id=self._evidenced_claim(snapshot)["claim_id"],
            decision_type="accept",
            reason="the citation supports the claim",
        )
        _validate(decision, self._schema("decision.schema.json"), "$")

    def test_a_delivery_satisfies_the_delivery_schema_for_both_strategies(self):
        from arena.delivery.synthesis import build_delivery
        from arena.delivery.version import RunContext, create_decision
        from arena.review.claims import snapshot_v1
        from arena.schema import _validate

        run_dir = self._run_with_claim()
        snapshot = snapshot_v1(run_dir)
        context = RunContext(run_dir)
        create_decision(
            context,
            claim_id=self._evidenced_claim(snapshot)["claim_id"],
            decision_type="accept",
            reason="the citation supports the claim",
        )
        schema = self._schema("delivery.schema.json")
        for index, strategy in enumerate(("winner", "fusion")):
            with self.subTest(strategy=strategy):
                delivery = build_delivery(
                    context, delivery_id=f"d{index}", delivery_strategy=strategy
                )
                _validate(delivery, schema, "$")

    def test_apply_and_export_schemas(self):
        for name in ("apply-plan.schema.json", "apply-approval.schema.json", "export-record.schema.json"):
            schema = self._schema(name)
            self.assertTrue(schema.get("required"))

    def test_check_schema_is_valid_json_schema(self):
        schema = self._schema("check.schema.json")
        self.assertIn("required", schema)  # top-level, not nested in properties
        self.assertNotIn("required", schema.get("properties", {}))
        self.assertIn("L3", schema["properties"]["layer"]["enum"])


class ProducerVsPublishedSchemaTests(unittest.TestCase):
    """CR-024: the published schemas must accept what the producers emit, and
    describe exactly the fields the loaders read — otherwise the contract is
    decorative and drift goes unnoticed (the failure mode F19 already fixed
    for the event/baseline/judge-review schemas)."""

    def _schema(self, name):
        return json.loads((SCHEMA_DIR / name).read_text())

    def test_a_production_plan_satisfies_the_execution_plan_schema(self):
        from arena.schema import _validate
        from arena.strategy.planner import build_execution_plan

        plan = build_execution_plan(
            task_text="reconcile the ledger",
            input_hash="a" * 64,
            workspace_type="Document",
            race_type=None,
            review_depth="Standard",
            strategy="race",
            permissions={"network": False, "shell": False},
            limits={"max_concurrency": 2},
            risk=None,
        )
        schema = self._schema("execution-plan.schema.json")
        _validate(plan, schema, "$")
        packed = build_execution_plan(
            task_text="reconcile the ledger",
            input_hash="a" * 64,
            workspace_type="Document",
            race_type=None,
            review_depth="Standard",
            strategy="race",
            permissions={"network": False, "shell": False},
            limits={"max_concurrency": 2},
            risk=None,
            pack_ref="contract-risk@1.0.0",
            pack_hash="b" * 64,
        )
        _validate(packed, schema, "$")
        # The newly published fields must carry what the planner computed.
        self.assertEqual(packed["role_plan_hash"], packed["execution_plan"]["role_plan_hash"])
        self.assertEqual(packed["pack_hash"], packed["execution_plan"]["pack_hash"])

    def test_agent_config_with_cli_entry_and_agent_dir_satisfies_the_config_schema(self):
        schema = self._schema("config.schema.json")
        agent_schema = schema["properties"]["agents"]["additionalProperties"]
        declared = set(agent_schema["properties"])
        self.assertIn("cli_entry", declared)
        self.assertIn("agent_dir", declared)
        # The loader's accepted agent keys (config.py is authoritative) must
        # all be declared: config schema agents.* is additionalProperties
        # false, so an undeclared key the loader reads would be rejected.
        loader_agent_keys = {"command", "enabled", "model", "effort", "cli_entry", "agent_dir"}
        self.assertLessEqual(loader_agent_keys, declared)
        agent = {"command": "claude", "enabled": True, "model": None,
                 "effort": None, "cli_entry": "claude", "agent_dir": "/tools/claude"}
        from arena.schema import _validate

        _validate(agent, agent_schema, "$.agents.claude")

    def test_task_pack_schema_matches_the_loader_contract(self):
        from arena.taskpacks.loader import PACK_DOC_KEYS

        schema = self._schema("task-pack.schema.json")
        declared = set(schema["properties"])
        # Every field the loader accepts is described by the schema...
        self.assertLessEqual(set(PACK_DOC_KEYS), declared)
        # ...and the stale "hash" field (never a pack.yaml key; the pack hash
        # is computed, not declared) is gone.
        self.assertNotIn("hash", declared)
        from arena.schema import _validate

        doc = {
            "id": "contract-risk", "version": "1.0.0",
            "min_core_version": "1.5.0", "workspace_type": "Document",
            "roles": ["worker"], "rubric": "r",
            "evidence_rules": "er", "assertions": ["a"],
            "permissions": {"network": False}, "acceptance_refs": ["a.md"],
            "license": "internal", "title": "t", "description": "d",
            "tags": ["audit"], "limits": {"max_files": 4},
            "delivery_strategy": "winner",
        }
        _validate(doc, schema, "$")

    def test_every_builtin_pack_result_template_satisfies_the_worker_schema(self):
        """CR-023: output-templates/result.json is handed to workers as the
        shape to fill in; a template violating the worker-result contract
        (legacy keys ``pack``/``unresolved``) teaches workers to emit records
        the schema rejects."""
        from arena.schema import load_worker_schema, validate_worker_result

        schema = load_worker_schema(SCHEMA_DIR / "worker-result.schema.json")
        template_paths = sorted((ROOT / "packs").glob("*/1.0.0/output-templates/result.json"))
        self.assertEqual(len(template_paths), 6, "all six builtin packs ship a result template")
        for path in template_paths:
            with self.subTest(pack=path.parent.parent.name):
                template = json.loads(path.read_text(encoding="utf-8"))
                validate_worker_result(template, schema)


if __name__ == "__main__":
    unittest.main()
