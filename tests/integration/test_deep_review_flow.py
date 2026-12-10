"""BB02/BB-T05/T08 integration: a Deep run records the ordered flow and
freeze refuses without completed Deep + recorded arbitration."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.judge_packet import JudgePacketError, freeze_verdict
from arena.manifest import Run, create_run
from arena.runner import start_run, wait_run


class DeepFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = default_config()
        self.config.strategy = "review"
        self.config.agents = {
            "claude": AgentConfig(command=str(Path("tests/fixtures/fake-cli/fake_agent.py").resolve()), enabled=True),
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_deep_run_records_deep_events(self):
        run_id = start_run(
            self.root, self.task, self.source, self.config, review_depth="Deep"
        )
        final = wait_run(self.root, run_id, timeout=30)
        self.assertEqual(final["state"], "AWAITING_JUDGE")
        events = [
            json.loads(line)
            for line in (self.root / "runs" / run_id / "events.jsonl").read_text().splitlines()
        ]
        kinds = [event["kind"] for event in events]
        # Phase R R04 fail-closed: without a configured real judge adapter the
        # Deep chain records INCOMPLETE, never fabricated completion.
        self.assertIn("DEEP_REVIEW_INCOMPLETE", kinds)
        self.assertNotIn("DEEP_REVIEW_COMPLETED", kinds)
        self.assertEqual(kinds.count("BASELINE_FROZEN"), 1)
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertFalse(manifest["review"]["deep"]["completed"])
        self.assertIn("evidence/domain", manifest["review"]["deep"]["reason"].lower())

    def _judging_run(self, review_record, artifacts=False):
        run = create_run(
            self.root,
            task_sha256="x" * 64,
            workspace_type="Document",
            config=self.config,
            review_depth="Deep",
        )
        run.run_dir.mkdir(parents=True, exist_ok=True)
        run.manifest["strategy"] = "review"
        run.manifest["review"] = review_record
        # R01: JUDGING must be derived from the event stream — drive the real
        # machine instead of forging the manifest compatibility view.
        from arena.runtime.lifecycle import transition_run

        for state in ("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
                     "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(run, state)
        run.save_manifest()
        (run.run_dir / "progress-map.json").write_text(json.dumps({"A": "claude"}))
        judge = run.run_dir / "judge"
        (judge / "packet").mkdir(parents=True)
        (judge / "packet-hash.json").write_text('{"sha256": "f" * 64}')
        (run.run_dir / "blind-map.json").write_text('{"sealed": true}')
        if artifacts:
            review_dir = run.run_dir / "review"
            (review_dir / "baseline").mkdir(parents=True)
            from arena.review.baseline import baseline_content_hash

            # F11: the recorded hash must describe the CONTENT on disk — freeze
            # re-derives it before binding, so a placeholder is a tampered record.
            baseline_body = {
                "candidate_hash": "c" * 32,
                # F-R02: freeze now refuses a hashes-only baseline.
                "schema_version": 2, "content_status": "complete",
                "input_snapshot_hash": "i" * 64,
                "verified_facts": [{"fact_id": "F1", "statement": "cap exceeded by 165.00"}],
                "evidence_refs": ["A1"],
            }
            (review_dir / "baseline" / "baseline.json").write_text(
                json.dumps({**baseline_body, "baseline_hash": baseline_content_hash(baseline_body)})
            )
            (review_dir / "report.json").write_text(json.dumps({
                "completed": True, "rank": None,
                "evidence_domain": {"evaluator_source": "http_api", "uncovered_claims": []},
            }))
            (review_dir / "arbitration").mkdir(parents=True)
            (review_dir / "arbitration" / "arbitration-1.json").write_text(
                json.dumps({"dispute_id": "d1", "decision": "upheld"})
            )
            (review_dir / "judges").mkdir(parents=True)
            (review_dir / "judges" / "judge-seed1.json").write_text(
                json.dumps({"role": "auditor", "candidate_hash": "c" * 32})
            )
        return run

    def test_freeze_refuses_without_completed_deep(self):
        run = self._judging_run({"completed": True, "deep": {"completed": False, "arbitration_recorded": False}})
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("Deep", str(ctx.exception))

    def test_freeze_refuses_without_arbitration(self):
        run = self._judging_run({"completed": True, "deep": {"completed": True, "arbitration_recorded": False}})
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("ARBITRATION_PENDING", str(ctx.exception))

    def test_freeze_succeeds_with_completed_deep(self):
        run = self._judging_run({"completed": True, "deep": {"completed": True, "arbitration_recorded": True}}, artifacts=True)
        freeze_verdict(run, "verdict", {})
        freeze = json.loads((run.run_dir / "judge" / "freeze.json").read_text())
        self.assertTrue(freeze["baseline_hash"])
        self.assertTrue(freeze["arbitration_hash"])
        self.assertTrue(freeze["judge_reviews_hash"])

    def test_freeze_refuses_a_tampered_baseline(self):
        """F11: freeze binds the baseline's CONTENT hash, and verifies it.

        ``freeze.json.baseline_hash`` used to be a hash of the file BYTES, so it
        could never equal ``baseline.json.baseline_hash``. Binding the content
        hash is only safe if the content is re-verified — otherwise an edited
        baseline would be vouched for by its own stale hash.
        """
        run = self._judging_run(
            {"completed": True, "deep": {"completed": True, "arbitration_recorded": True}},
            artifacts=True,
        )
        baseline_path = run.run_dir / "review" / "baseline" / "baseline.json"
        record = json.loads(baseline_path.read_text())
        record["verified_facts"].append(
            {"fact_id": "F2", "statement": "an injected fact that was never derived"}
        )
        baseline_path.write_text(json.dumps(record))
        with self.assertRaises(ValueError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("BASELINE_TAMPERED", str(ctx.exception))
        self.assertFalse((run.run_dir / "judge" / "freeze.json").exists())

    def test_freeze_hash_binding_incomplete_writes_nothing(self):
        # Arbitration recorded but NO baseline/judge artifacts: freeze must
        # raise HASH_BINDING_INCOMPLETE BEFORE writing verdict.md/freeze.json
        # (a wedged freeze.json blocks retries).
        run = self._judging_run({"completed": True, "deep": {"completed": True, "arbitration_recorded": True}})
        arbitration = run.run_dir / "review" / "arbitration"
        arbitration.mkdir(parents=True, exist_ok=True)
        (arbitration / "arbitration-1.json").write_text(json.dumps({"decision": "upheld"}))
        before = sorted(p.relative_to(run.run_dir) for p in run.run_dir.rglob("*") if p.is_file())
        with self.assertRaises(JudgePacketError) as ctx:
            freeze_verdict(run, "verdict", {})
        self.assertIn("HASH_BINDING_INCOMPLETE", str(ctx.exception))
        after = sorted(p.relative_to(run.run_dir) for p in run.run_dir.rglob("*") if p.is_file())
        self.assertEqual(before, after)
        self.assertFalse((run.run_dir / "judge" / "freeze.json").exists())
