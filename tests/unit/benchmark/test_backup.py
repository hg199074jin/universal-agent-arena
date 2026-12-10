"""D05: report export (sanitized) + backup/restore hash validation (D-T12)."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.backup import BackupError, backup_root, export_report, restore_backup
from arena.benchmark.golden import confirm, propose, tombstone, _oracle_content_hash
from arena.benchmark.track import create_trial, create_track


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        record = propose(self.root, case_id="case-b", version="1.0.0",
                        input_hash="a" * 64, oracle_version="v1", split="dev",
                        claim="secret claim")
        confirm(self.root, case_id="case-b", version="1.0.0", redaction_confirmed=True,
                authorization_ref="auth", reason="r", oracle_reviewed_hash=_oracle_content_hash(record),
                channel="cli_tty", actor="human", human_reviewer="op")
        create_track(self.root, track_id="t-b", version="1.0.0",
                     case_refs=[{"case_id": "case-b", "version": "1.0.0",
                              "input_hash": "a" * 64, "oracle_version": "v1"}],
                     rubric="r", acceptance="a", trial_policy={"budget": 3, "seed": 1})
        create_trial(self.root, track_id="t-b", version="1.0.0", case_id="case-b", status="completed")

    def test_export_report_is_sanitized(self):
        report = export_report(self.root, cohort="track")
        self.assertEqual(report["cohort"], "track")
        self.assertEqual(report["metric_definition_version"], "1.3")
        self.assertNotIn("secret claim", str(report))
        path = self.root / "benchmark" / "reports" / "report-track.json"
        self.assertTrue(path.is_file())

    def test_backup_restore_roundtrip(self):
        self._seed()
        backup_dir = self.root / "backups" / "snap-1"
        manifest = backup_root(self.root, backup_dir=backup_dir)
        self.assertGreater(len(manifest["streams"]), 0)

        result = restore_backup(self.root, backup_dir=backup_dir)
        self.assertGreater(result["restored_streams"], 0)
        self.assertTrue(result["tombstones_preserved"])

    def test_tampered_backup_refuses_restore(self):
        self._seed()
        backup_dir = self.root / "backups" / "snap-1"
        backup_root(self.root, backup_dir=backup_dir)
        tampered = backup_dir / "benchmark" / "golden-catalog.jsonl"
        original = tampered.read_bytes()
        tampered.write_bytes(b"corrupted")
        with self.assertRaises(BackupError):
            restore_backup(self.root, backup_dir=backup_dir)
        tampered.write_bytes(original)


    def test_export_masks_human_reviewer(self):
        # I6: de-identification is PROVABLE — the completion actor (a human id)
        # is replaced by sha256(salt+id)[:12] and the raw id appears nowhere,
        # while every numeric field is left exactly as the aggregation produced.
        import hashlib

        from arena.benchmark.mappings import (
            complete_evaluation, confirm_mapping, evaluation_key, propose_mapping,
        )

        unique_reviewer = "reviewer-7f3a-ops-42"
        self._seed()  # confirms case-b@1.0.0 as frozen oracle (claim text present)
        mapping = propose_mapping(
            self.root, track_ref="", trial="", run_id="run-x",
            candidate="claude", point_id="case-b@1.0.0", oracle_version="v1",
            case_id="case-b", case_version="1.0.0",
        )
        confirm_mapping(
            self.root, mapping_id=mapping["mapping_id"], reviewer="op",
            channel="tty", reviewed_hash="h" * 32, reason="checked",
        )
        complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="production", run_id="run-x", candidate_id="claude",
                oracle_version="v1", case_id="case-b", case_version="1.0.0",
            ),
            oracle_points=["case-b@1.0.0"],
            reviewed_point_ids=["case-b@1.0.0"],
            confirmed_point_ids=["case-b@1.0.0"],
            confirmed_false_claim_ids=[],
            actor=unique_reviewer,
            channel="cli_tty",
            reason="reviewed",
        )
        report = export_report(self.root, cohort="production")
        serialized = json.dumps(report)
        salt = report["sanitization"]["alias_salt"]
        expected_alias = hashlib.sha256((salt + unique_reviewer).encode()).hexdigest()[:12]

        self.assertEqual(report["metrics"]["units"][0]["completion_actor"], expected_alias)
        self.assertNotIn(unique_reviewer, serialized)  # raw reviewer id never exported
        self.assertNotIn("secret claim", serialized)  # oracle text never exported
        self.assertEqual(report["metrics"]["quality"]["tp"], 1)
        # per-report salt prevents cross-report linkage of the same reviewer
        second = export_report(self.root, cohort="production")
        self.assertNotEqual(second["sanitization"]["alias_salt"], salt)

    def test_restore_refuses_any_post_backup_divergence(self):
        # P2-2: not only tombstones — ANY event after the backup would be
        # silently discarded, so restore refuses.
        self._seed()
        backup_dir = self.root / "backups" / "snap-1"
        backup_root(self.root, backup_dir=backup_dir)
        stream = self.root / "benchmark" / "golden-catalog.jsonl"
        with stream.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"kind": "POST_BACKUP_EVENT"}) + "\n")
        with self.assertRaises(BackupError):
            restore_backup(self.root, backup_dir=backup_dir)

    def test_backup_dir_overlap_refused(self):
        # P2-4: a backup inside the data root would corrupt itself — refused.
        self._seed()
        with self.assertRaises(BackupError):
            backup_root(self.root, backup_dir=self.root / "benchmark" / "snap-inside")

    def test_export_excludes_tombstoned_case(self):
        # M1 / 05 §1: a tombstoned case keeps its frozen history but leaves the
        # ACTIVE statistics — its oracle text must not appear and it must count
        # for nothing (and must not be re-charged as a false positive either).
        record = propose(self.root, case_id="case-t", version="1.0.0",
                        input_hash="a" * 64, oracle_version="v1", split="dev",
                        claim="will be deleted")
        confirm(self.root, case_id="case-t", version="1.0.0", redaction_confirmed=True,
                authorization_ref="a", reason="r", oracle_reviewed_hash=_oracle_content_hash(record),
                channel="cli_tty", actor="human", human_reviewer="rev-t")
        tombstone(self.root, case_id="case-t", version="1.0.0",
                  authorization_ref="a2", reason="obsolete")
        report = export_report(self.root, cohort="track")
        quality = report["metrics"]["quality"]
        self.assertEqual(quality["tp"], 0)
        self.assertEqual(quality["fp"], 0)
        self.assertNotIn("will be deleted", json.dumps(report))


if __name__ == "__main__":
    unittest.main()


class Round3RedTests(unittest.TestCase):
    """Round-3 review P0-1: restore must not resurrect later tombstones."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _seed_confirmed(self):
        record = propose(self.root, case_id="case-x", version="1.0.0",
                        input_hash="a" * 64, oracle_version="v1", split="dev",
                        claim="oracle text")
        confirm(self.root, case_id="case-x", version="1.0.0", redaction_confirmed=True,
                authorization_ref="a", reason="r", oracle_reviewed_hash=_oracle_content_hash(record),
                channel="cli_tty", actor="human", human_reviewer="op")

    def test_restore_does_not_resurrect_later_tombstone(self):
        self._seed_confirmed()
        backup_dir = self.root / "backups" / "t1"
        backup_root(self.root, backup_dir=backup_dir)
        # tombstone AFTER the backup
        tombstone(self.root, case_id="case-x", version="1.0.0",
                  authorization_ref="a2", reason="obsolete")
        # restore the older backup: must REFUSE (tombstone post-dates backup)
        from arena.benchmark.backup import BackupError

        with self.assertRaises(BackupError):
            restore_backup(self.root, backup_dir=backup_dir)
        # case-x stays unreadable
        from arena.benchmark.golden import show, GoldenError

        with self.assertRaises(GoldenError):
            show(self.root, case_id="case-x")
