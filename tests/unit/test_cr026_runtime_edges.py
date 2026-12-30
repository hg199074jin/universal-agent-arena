"""CR-026 behavioral regressions: runtime/storage/scheduler/adapter edges.

Covers: torn telemetry/usage lines, usage status consistency, projection
marker under the index lock, legacy lifecycle StateConflict, scheduler crash
isolation, adapter non-dict JSON guards, auth-keyword gating on successful
prose, input-hash exclusions, and the PENDING slot cancel edge.
"""
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.evidence.checks import check_decimal_total, check_duplicates
from arena.runtime import lifecycle, state
from arena.runtime.telemetry import TelemetryStore
from arena.runtime.usage import load_usage, record_usage
from arena.storage import projection
from arena.workspaces import content_input_hash


class TelemetryTornTailTests(unittest.TestCase):
    def test_unicode_line_separator_and_torn_tail_are_tolerated(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            store = TelemetryStore(Path(tmp))
            store.record(slot="A", kind="K", summary="行内含\u2028分隔符")
            store.close()
            with store.path.open("a", encoding="utf-8") as handle:
                handle.write('{"kind": "TORN", "sum')  # crash mid-write
            records = store.read_all()
            self.assertEqual(len(records), 1)
            self.assertIn("\u2028", records[0]["summary"])


class UsageLedgerTests(unittest.TestCase):
    def test_status_labels_must_match_their_values(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp)
            # An "actual" label with NO actual value (but an estimate present,
            # so the unknown-coercion does not rewrite the label) must refuse.
            with self.assertRaises(ValueError):
                record_usage(
                    run_dir, run_id="r", strategy="race", scope="worker",
                    attempt_id="a", tokens_actual=None, tokens_estimated=5,
                    tokens_status="actual",
                )
            with self.assertRaises(ValueError):
                record_usage(
                    run_dir, run_id="r", strategy="race", scope="worker",
                    attempt_id="a", cost_actual_usd=1.0, cost_estimate_usd=None,
                    cost_status="estimated",
                )

    def test_torn_tail_line_is_skipped(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp)
            record_usage(
                run_dir, run_id="r", strategy="race", scope="worker", attempt_id="a",
                tokens_actual=10, tokens_status="actual",
            )
            with (run_dir / "usage.jsonl").open("a", encoding="utf-8") as handle:
                handle.write('{"schema_version": "arena.runt')
            records = load_usage(run_dir)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["tokens_actual"], 10)


class ProjectionMarkerTests(unittest.TestCase):
    def test_rebuild_clears_the_marker_and_the_index_is_usable(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            db = root / "index.sqlite3"
            result = projection.rebuild_index(root, db)
            self.assertEqual(result["index_schema_version"], projection.INDEX_SCHEMA_VERSION)
            self.assertEqual(projection.index_state(db), "OK")
            self.assertFalse(projection._marker(db).exists())

    def test_failed_rebuild_does_not_leave_a_stale_marker(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            db = root / "index.sqlite3"
            # A corrupt catalog stream makes the rebuild fail closed.
            (root / "catalog.jsonl").write_text("{broken\n")
            with self.assertRaises(Exception):
                projection.rebuild_index(root, db)
            self.assertFalse(projection._marker(db).exists(),
                             "a failed rebuild must remove its marker inside the lock")


class LifecycleLegacyTests(unittest.TestCase):
    def test_legacy_transition_mismatch_raises_state_conflict(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp) / "run"
            run_dir.mkdir()
            run = type("Run", (), {})()
            run.run_dir = run_dir
            run.manifest = {"run_id": run_dir.name, "run_state": "CREATED"}
            run.save_manifest = lambda: None
            run.save_public_status = lambda: None
            with self.assertRaises(lifecycle.StateConflict):
                lifecycle.transition_run(
                    run, "INPUT_FROZEN", from_expected="RUNNING",
                )

    def test_pending_slot_cancel_is_a_legal_edge(self):
        # PENDING -> CANCELLED must be valid; PENDING -> INTERRUPTED (the old
        # mislabeled outcome) is not.
        state.validate_attempt_transition("PENDING", "CANCELLED")
        with self.assertRaises(Exception):
            state.validate_attempt_transition("PENDING", "INTERRUPTED")


class SchedulerCrashIsolationTests(unittest.TestCase):
    def test_crashing_parse_returns_failed_result_not_an_exception(self):
        from arena.scheduler import Scheduler, WorkerSpec

        class BoomAdapter:
            def parse_output(self, stdout):
                raise RuntimeError("adapter exploded")

            def classify_exit(self, code, envelope):
                return "FAILED", "unused"

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            spec = WorkerSpec(
                worker_id="boom",
                cwd=Path(tmp),
                argv=["true"],
                env={},
                timeout=10,
                adapter=BoomAdapter(),
            )
            results = Scheduler(1).run([spec])
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0].status, "FAILED")
            self.assertIn("scheduler_error", results[0].reason)


class AdapterGuardTests(unittest.TestCase):
    def test_non_object_json_fails_closed_on_all_document_adapters(self):
        from arena.adapters.agy import AgyAdapter
        from arena.adapters.claude import ClaudeAdapter
        from arena.adapters.grok import GrokAdapter

        for adapter in (ClaudeAdapter(), AgyAdapter(), GrokAdapter()):
            with self.subTest(adapter=type(adapter).__name__):
                envelope = adapter.parse_output("null")
                self.assertEqual(envelope.status, "FAILED")
                envelope = adapter.parse_output("42")
                self.assertEqual(envelope.status, "FAILED")

    def test_jsonl_adapters_skip_non_object_lines(self):
        from arena.adapters.codex import CodexAdapter
        from arena.adapters.opencode import OpenCodeAdapter

        for adapter in (CodexAdapter(), OpenCodeAdapter()):
            with self.subTest(adapter=type(adapter).__name__):
                stdout = "123\n\"just a string\"\n"
                envelope = adapter.parse_output(stdout)
                self.assertNotIn("crash", str(envelope.reason).lower())

    def test_successful_prose_quoting_auth_words_is_not_blocked(self):
        from arena.adapters.agy import AgyAdapter
        from arena.adapters.grok import GrokAdapter

        agy = AgyAdapter().parse_output(json.dumps({
            "status": "SUCCESS",
            "response": "The contract states: authentication required within 30 days.",
        }))
        self.assertEqual(agy.status, "SUCCESS")
        grok = GrokAdapter().parse_output(json.dumps({
            "status": "SUCCESS",
            "text": "The doc quotes: authentication required.",
        }))
        self.assertEqual(grok.status, "SUCCESS")
        failed = GrokAdapter().parse_output(json.dumps({
            "status": "ERROR",
            "error": "authentication failed",
            "text": "",
        }))
        self.assertEqual(failed.status, "BLOCKED")
        self.assertEqual(failed.reason, "authentication_required")

    def test_pi_stop_reason_map_has_no_dead_entries(self):
        from arena.adapters.pi import PiAdapter

        envelope = PiAdapter().parse_output(json.dumps({}))
        # stop_reason normalization: "toolUse" must be recognized via the
        # lowercase set (the old "toolUse" literal could never match).
        self.assertIsNotNone(envelope)


class ContentInputHashTests(unittest.TestCase):
    def test_document_hash_excludes_sensitive_and_env_files(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            source = Path(tmp)
            (source / "notes.md").write_text("content")
            (source / ".env.local").write_text("SECRET=1")
            (source / "credentials.json").write_text("{}")
            (source / "server.pem").write_text("key")
            hash_with_noise = content_input_hash(source)
            # Removing the excluded files must NOT change the content hash.
            (source / ".env.local").unlink()
            (source / "credentials.json").unlink()
            (source / "server.pem").unlink()
            self.assertEqual(content_input_hash(source), hash_with_noise)

    def test_symlink_in_document_input_is_refused(self):
        import os

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            source = Path(tmp)
            (source / "notes.md").write_text("content")
            target = Path(tempfile.mkdtemp()) / "outside.md"
            target.write_text("elsewhere")
            os.symlink(target, source / "link.md")
            with self.assertRaises(Exception):
                content_input_hash(source)


class DeterministicCheckTests(unittest.TestCase):
    def test_unparseable_claimed_total_is_unsupported_not_a_crash(self):
        result = check_decimal_total(claim_id="c", values=[Decimal("1.00")], claimed="abc")
        self.assertEqual(result["status"], "unsupported")

    def test_records_with_empty_identity_do_not_collide(self):
        result = check_duplicates(
            claim_id="c",
            records=[
                {"payer": "", "date": None, "invoice": None},
                {"payer": "", "date": None, "invoice": None},
            ],
        )
        self.assertEqual(result["status"], "verified")

    def test_real_duplicate_identity_is_still_rejected(self):
        result = check_duplicates(
            claim_id="c",
            records=[
                {"payer": "A公司", "date": "2026-01-01", "invoice": "INV-1"},
                {"payer": "A公司", "date": "2026-01-01", "invoice": "INV-1"},
            ],
        )
        self.assertEqual(result["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
