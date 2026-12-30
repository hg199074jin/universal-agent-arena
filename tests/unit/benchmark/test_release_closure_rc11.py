"""RC11: whole-authority backup, stable snapshots and safe restore.

Pins the contract that the old backup missed: mappings/evaluations/comparison
authority is included, the manifest describes target bytes (hash + size + type +
stream seq/hash), a writer or mid-copy change refuses the snapshot, publish is
staging + atomic rename, and restore refuses every form of divergence instead of
overwriting new facts.
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from arena.benchmark.backup import BackupError, backup_root, restore_backup
from arena.benchmark.golden import _oracle_content_hash, confirm, propose
from arena.benchmark.aggregation import evaluate
from arena.benchmark.mappings import (
    complete_evaluation,
    confirm_mapping,
    evaluation_key,
    propose_mapping,
)
from arena.runtime.locks import StreamWriteLock


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_golden(self, *, case_id="case-a", claim="ledger total 165.00"):
        record = propose(
            self.root, case_id=case_id, version="1.0", input_hash="a" * 64,
            oracle_version="v1", split="dev", claim=claim,
        )
        confirm(
            self.root, case_id=case_id, version="1.0", redaction_confirmed=True,
            authorization_ref="auth-1", reason="human reviewed",
            oracle_reviewed_hash=_oracle_content_hash(record),
            channel="cli_tty", actor="human", human_reviewer="operator",
        )
        return f"{case_id}@1.0"

    def _seed_evaluation(self, point="case-a@1.0"):
        mapping = propose_mapping(
            self.root, track_ref="", trial="", run_id="run-a",
            candidate="claude", point_id=point, oracle_version="v1",
            case_id="case-a", case_version="1.0",
        )
        confirm_mapping(
            self.root, mapping_id=mapping["mapping_id"], reviewer="human",
            channel="cli", reviewed_hash="h" * 16, reason="confirmed",
        )
        complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="production", run_id="run-a", candidate_id="claude",
                oracle_version="v1", case_id="case-a", case_version="1.0",
            ),
            oracle_points=[point], reviewed_point_ids=[point],
            confirmed_point_ids=[point], confirmed_false_claim_ids=[],
            actor="human", channel="cli", reason="reviewed the frozen oracle",
        )


class BackupAuthorityTests(_Base):
    def test_backup_contains_every_authority_stream_and_comparison(self):
        point = self._seed_golden()
        self._seed_evaluation(point)
        auth = self.root / "benchmark"
        (auth / "comparisons").mkdir()
        (auth / "comparisons" / "cmp-1.json").write_text(
            json.dumps({"comparison_id": "cmp-1"}), encoding="utf-8",
        )

        manifest = backup_root(self.root, backup_dir=self.root / "backups" / "b1")

        for name in (
            "benchmark/golden-catalog.jsonl", "mappings/events.jsonl",
            "evaluations/events.jsonl", "benchmark/comparisons/cmp-1.json",
        ):
            self.assertIn(name, manifest["files"])
            self.assertIn(name, manifest["file_entries"])
            self.assertEqual(manifest["file_entries"][name]["type"], "file")
            self.assertGreater(manifest["file_entries"][name]["size"], 0)
        self.assertGreater(manifest["stream_details"]["mappings/events.jsonl"]["seq"], 0)
        self.assertGreater(manifest["stream_details"]["evaluations/events.jsonl"]["seq"], 0)
        self.assertIn("run-a", manifest["run_refs"])
        self.assertFalse(manifest["scope"]["run_data_copied"])

    def test_active_writer_refuses_the_snapshot(self):
        self._seed_golden()
        stream = self.root / "benchmark" / "golden-catalog.jsonl"
        ready = threading.Event()
        release = threading.Event()

        def hold():
            with StreamWriteLock(stream, timeout=5):
                ready.set()
                release.wait(5)

        thread = threading.Thread(target=hold)
        thread.start()
        try:
            self.assertTrue(ready.wait(2))
            with self.assertRaises(BackupError) as caught:
                backup_root(self.root, backup_dir=self.root / "backups" / "busy")
            self.assertIn("active writer", str(caught.exception))
        finally:
            release.set()
            thread.join(timeout=5)

    def test_a_failed_copy_publishes_nothing(self):
        self._seed_golden()
        backup_dir = self.root / "backups" / "interrupted"

        calls = {"n": 0}
        original = backup_root.__globals__["_copy_verified"]

        def fail_after_first(src_file, dest_file):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("simulated interruption")
            return original(src_file, dest_file)

        with mock.patch.dict(backup_root.__globals__, {"_copy_verified": fail_after_first}):
            with self.assertRaises(OSError):
                backup_root(self.root, backup_dir=backup_dir)

        self.assertFalse(backup_dir.exists(), "an interrupted backup was published")
        self.assertEqual(
            [p.name for p in (self.root / "backups").iterdir() if p.name.startswith(".")],
            [],
            "staging was left behind",
        )

    def test_an_existing_backup_is_never_overwritten(self):
        self._seed_golden()
        backup_dir = self.root / "backups" / "existing"
        backup_root(self.root, backup_dir=backup_dir)
        with self.assertRaises(BackupError):
            backup_root(self.root, backup_dir=backup_dir)


class RestoreSafetyTests(_Base):
    def test_fresh_root_restores_mappings_evaluations_and_identical_metrics(self):
        point = self._seed_golden()
        self._seed_evaluation(point)
        before = evaluate(
            self.root, cohort="production", oracle_points=[point],
        )
        backup_dir = self.root / "backups" / "b1"
        backup_root(self.root, backup_dir=backup_dir)

        fresh = self.root / "fresh"
        result = restore_backup(fresh, backup_dir=backup_dir)
        after = evaluate(fresh, cohort="production", oracle_points=[point])

        self.assertEqual(result["scope"], "benchmark-authority")
        self.assertFalse(result["run_data_copied"])
        self.assertEqual(
            (before["tp"], before["fp"], before["fn"]),
            (after["tp"], after["fp"], after["fn"]),
        )
        self.assertEqual(before["quality"], after["quality"])
        self.assertEqual(before["status"], after["status"])
        self.assertEqual(before["profiles"], after["profiles"])
        self.assertEqual(before["trends"], after["trends"])
        self.assertEqual((fresh / "mappings" / "events.jsonl").is_file(), True)
        self.assertEqual((fresh / "evaluations" / "events.jsonl").is_file(), True)

    def test_restore_refuses_an_unlisted_backup_file(self):
        self._seed_golden()
        backup_dir = self.root / "backups" / "b1"
        backup_root(self.root, backup_dir=backup_dir)
        (backup_dir / "extra.txt").write_text("not in the manifest", encoding="utf-8")

        with self.assertRaises(BackupError) as caught:
            restore_backup(self.root, backup_dir=backup_dir)
        self.assertIn("not listed", str(caught.exception))

    def test_restore_refuses_a_missing_authority_stream(self):
        self._seed_golden()
        backup_dir = self.root / "backups" / "b1"
        backup_root(self.root, backup_dir=backup_dir)
        # A new authority stream appeared after the backup; restoring the old
        # snapshot would silently lose it.
        self._seed_evaluation("case-a@1.0")

        with self.assertRaises(BackupError) as caught:
            restore_backup(self.root, backup_dir=backup_dir)
        self.assertIn("missing the authority stream", str(caught.exception))

    def test_restore_refuses_to_discard_a_new_artifact(self):
        self._seed_golden()
        backup_dir = self.root / "backups" / "b1"
        backup_root(self.root, backup_dir=backup_dir)
        new_artifact = self.root / "benchmark" / "golden" / "case-z"
        new_artifact.mkdir(parents=True)
        (new_artifact / "v1.json").write_text("{}", encoding="utf-8")

        with self.assertRaises(BackupError) as caught:
            restore_backup(self.root, backup_dir=backup_dir)
        self.assertIn("discard facts", str(caught.exception))

    def test_repeated_restore_is_stable(self):
        self._seed_golden()
        backup_dir = self.root / "backups" / "b1"
        backup_root(self.root, backup_dir=backup_dir)

        first = restore_backup(self.root, backup_dir=backup_dir)
        second = restore_backup(self.root, backup_dir=backup_dir)

        self.assertEqual(first["files_verified"], second["files_verified"])
        self.assertEqual(first["restored_streams"], second["restored_streams"])

    def test_restore_refuses_a_tampered_size_even_with_the_same_hash(self):
        self._seed_golden()
        backup_dir = self.root / "backups" / "b1"
        manifest = backup_root(self.root, backup_dir=backup_dir)
        # A size field that disagrees with the bytes is refused before any
        # target is touched; a correct hash alone is not enough.
        manifest["file_entries"]["benchmark/golden-catalog.jsonl"]["size"] += 1
        (backup_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

        with self.assertRaises(BackupError) as caught:
            restore_backup(self.root, backup_dir=backup_dir)
        self.assertIn("size mismatch", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
