import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from arena.adapters.base import Envelope
from arena.config import AgentConfig, default_config
from arena.manifest import create_run
from arena.runner import _record_attempt_usage
from arena.runtime.usage import load_usage
from arena.runtime.magpie_usage import correlate_magpie_usage


class Issue9RuntimeTests(unittest.TestCase):
    def record_partial_observation(self, rows):
        config = default_config()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="a" * 64, workspace_type="Document", config=config)
            usage_path = Path(tmp) / "magpie-usage.jsonl"
            usage_path.write_text(
                "\n".join(json.dumps(row) for row in rows) + "\n",
                encoding="utf-8",
            )
            worker = run.manifest["workers"]["claude"]
            worker["model_evidence"] = {
                "requested": {"model": "model-a", "effort": "high"},
                "configured": {"model": "model-a", "effort": "high"},
                "observed": {"model": "model-a", "effort": "high"},
            }
            result = SimpleNamespace(
                worker_id="claude",
                envelope=Envelope(
                    status="SUCCESS",
                    model="model-a",
                    usage={},
                    session_id="s-partial",
                ),
                elapsed_seconds=1.0,
                observed_concurrency=1,
                status="SUCCESS",
                reason="",
                log_paths={},
            )
            with patch.dict(os.environ, {"MAGPIE_USAGE_PATH": str(usage_path)}):
                _record_attempt_usage(run, result, "attempt-partial")
            persisted = json.loads(
                (run.run_dir / "attempts" / "attempt-partial" / "model-evidence.json")
                .read_text(encoding="utf-8")
            )
            return worker["model_evidence"], persisted

    def test_magpie_correlation_requires_exact_session_match(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "usage.jsonl"
            rows = [
                {"session": "s1", "asked_effort": "medium", "effort": "high", "in": 10, "out": 2},
                {"session": "s1", "asked_effort": "medium", "effort": "high", "in": 5, "out": 3},
                {"session": "s2", "asked_effort": "low", "effort": "low", "in": 1, "out": 1},
            ]
            path.write_text("\n".join(json.dumps(row) for row in rows), encoding="utf-8")
            matched = correlate_magpie_usage("s1", usage_path=path)
            self.assertEqual(matched["status"], "matched")
            self.assertEqual(matched["request_count"], 2)
            self.assertEqual(matched["served_efforts"], ["high"])
            self.assertEqual(correlate_magpie_usage("missing", usage_path=path)["status"], "unknown")

    def test_magpie_correlation_ignores_bad_rows_and_keeps_missing_tokens_unknown(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "usage.jsonl"
            path.write_text(
                "[]\n" + json.dumps({"session": "s1", "effort": "low", "in": 10}) + "\n",
                encoding="utf-8",
            )
            matched = correlate_magpie_usage("s1", usage_path=path)
            self.assertEqual(matched["status"], "matched")
            self.assertEqual(matched["input_tokens"], 10)
            self.assertIsNone(matched["output_tokens"])

    def test_five_enabled_workers_get_unique_anonymous_slots(self):
        config = default_config()
        config.agents = {
            name: AgentConfig(enabled=True, model="magpie/zhipu/glm-5.4", effort="low")
            for name in ("claude", "grok", "pi", "stepcode", "opencode")
        }
        config.max_concurrency = 4
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="a" * 64, workspace_type="Document", config=config)
            self.assertEqual(set(run.slot_to_worker), set("ABCDE"))
            self.assertEqual(len(set(run.slot_to_worker.values())), 5)
            self.assertEqual(set(run.manifest["workers"]), set(config.agents))

    def test_attempt_usage_keeps_unknown_cost_separate_from_estimate(self):
        config = default_config()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="a" * 64, workspace_type="Document", config=config)
            worker = run.manifest["workers"]["claude"]
            worker["model_evidence"] = {
                "requested": {"model": "m", "effort": "low"},
                "observed": {"model": "m", "effort": "low"},
            }
            result = SimpleNamespace(
                worker_id="claude",
                envelope=Envelope(
                    status="SUCCESS",
                    usage={"input": 10, "output": 5, "cost": {"total": 0.01}},
                    request_id="req-1",
                    session_id="sess-1",
                ),
                elapsed_seconds=1.5,
                observed_concurrency=1,
                status="SUCCESS",
                reason="",
            )
            _record_attempt_usage(run, result, "attempt-1")
            records = load_usage(run.run_dir)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["tokens_actual"], 15)
            self.assertIsNone(records[0]["cost_actual_usd"])
            self.assertEqual(records[0]["cost_estimate_usd"], 0.01)
            self.assertEqual(records[0]["extra"]["request_id"], "req-1")

    def test_attempt_usage_unknown_is_not_zero(self):
        config = default_config()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="a" * 64, workspace_type="Document", config=config)
            result = SimpleNamespace(
                worker_id="claude",
                envelope=None,
                elapsed_seconds=1.0,
                observed_concurrency=1,
                status="TIMEOUT",
                reason="timeout",
            )
            _record_attempt_usage(run, result, "attempt-2")
            record = load_usage(run.run_dir)[0]
            self.assertIsNone(record["tokens_actual"])
            self.assertIsNone(record["cost_actual_usd"])
            self.assertIsNone(record["cost_estimate_usd"])
            self.assertEqual(record["tokens_status"], "unknown")
            self.assertEqual(record["cost_status"], "unknown")

    def test_partial_token_usage_stays_unknown_instead_of_summing_with_zero(self):
        config = default_config()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="a" * 64, workspace_type="Document", config=config)
            result = SimpleNamespace(
                worker_id="claude",
                envelope=Envelope(status="SUCCESS", usage={"input": 10}),
                elapsed_seconds=1.0,
                observed_concurrency=1,
                status="SUCCESS",
                reason="",
            )
            _record_attempt_usage(run, result, "attempt-partial")
            record = load_usage(run.run_dir)[0]
            self.assertIsNone(record["tokens_actual"])
            self.assertEqual(record["tokens_status"], "unknown")

    def test_partial_served_effort_keeps_observed_unknown(self):
        evidence, persisted = self.record_partial_observation([
            {"session": "s-partial", "served": "model-a", "effort": "high"},
            {"session": "s-partial", "served": "model-a"},
        ])
        self.assertEqual(evidence["observed"]["model"], "model-a")
        self.assertIsNone(evidence["observed"]["effort"])
        self.assertEqual(evidence["observed"]["reason"], "magpie_usage_incomplete")
        self.assertEqual(evidence["verification"]["status"], "unknown")
        self.assertFalse(evidence["verification"]["strict_rank_eligible"])
        self.assertTrue(persisted["magpie_correlation"]["models_complete"])
        self.assertFalse(persisted["magpie_correlation"]["efforts_complete"])

    def test_partial_served_model_keeps_observed_unknown(self):
        evidence, persisted = self.record_partial_observation([
            {"session": "s-partial", "served": "model-a", "effort": "high"},
            {"session": "s-partial", "effort": "high"},
        ])
        self.assertIsNone(evidence["observed"]["model"])
        self.assertEqual(evidence["observed"]["effort"], "high")
        self.assertEqual(evidence["observed"]["reason"], "magpie_usage_incomplete")
        self.assertEqual(evidence["verification"]["status"], "unknown")
        self.assertFalse(evidence["verification"]["strict_rank_eligible"])
        self.assertTrue(persisted["magpie_correlation"]["efforts_complete"])
        self.assertFalse(persisted["magpie_correlation"]["models_complete"])

    def test_multiple_magpie_models_do_not_fall_back_to_cli_model(self):
        config = default_config()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="a" * 64, workspace_type="Document", config=config)
            usage_path = Path(tmp) / "magpie-usage.jsonl"
            usage_path.write_text(
                json.dumps({"session": "s-multi", "served": "model-a", "effort": "high"}) + "\n" +
                json.dumps({"session": "s-multi", "served": "model-b", "effort": "high"}) + "\n",
                encoding="utf-8",
            )
            worker = run.manifest["workers"]["claude"]
            worker["model_evidence"] = {
                "requested": {"model": "model-a", "effort": "high"},
                "observed": {"model": "model-a", "effort": None},
            }
            result = SimpleNamespace(
                worker_id="claude",
                envelope=Envelope(status="SUCCESS", model="model-a", usage={}, session_id="s-multi"),
                elapsed_seconds=1.0,
                observed_concurrency=1,
                status="SUCCESS",
                reason="",
                log_paths={},
            )
            with patch.dict(os.environ, {"MAGPIE_USAGE_PATH": str(usage_path)}):
                _record_attempt_usage(run, result, "attempt-multi")
            self.assertIsNone(worker["model_evidence"]["observed"]["model"])
            self.assertFalse(worker["model_evidence"]["verification"]["strict_rank_eligible"])


if __name__ == "__main__":
    unittest.main()
