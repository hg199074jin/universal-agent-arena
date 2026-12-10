"""BA01/BA-T01: evidence ingest keeps hashes/legacy honest and is deterministic."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena.evidence.ingest import EXTRACTOR_VERSION, ingest_snapshot


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "notes.md").write_text("# Notes\nline two\nline three\n" * 30)
        (self.source / "plain.txt").write_text("alpha\nbeta\n" * 40)
        (self.source / "table.csv").write_text("name,amount\nalice,10\nbob,20\n")
        self.run_dir = self.root / "runs" / "run-1"
        self.run_dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_manifest_summary_hashes_and_no_source_mutation(self):
        before = {
            path.relative_to(self.source).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in self.source.rglob("*") if path.is_file()
        }
        snapshot = ingest_snapshot(self.run_dir, self.source, limits={"max_files": 100})
        summary = snapshot["manifest"]
        self.assertEqual(summary["file_count"], 3)
        self.assertEqual(summary["extractor_version"], EXTRACTOR_VERSION)
        by_path = {item["relative_path"]: item for item in summary["files"]}
        for relative, digest in before.items():
            self.assertEqual(by_path[relative]["sha256"], digest)
            self.assertGreater(by_path[relative]["size"], 0)
        self.assertEqual(by_path["notes.md"]["type"], "markdown")
        self.assertEqual(by_path["plain.txt"]["type"], "text")
        self.assertEqual(by_path["table.csv"]["type"], "csv")
        after = {
            path.relative_to(self.source).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in self.source.rglob("*") if path.is_file()
        }
        self.assertEqual(before, after, "ingest must not rewrite frozen input")
        self.assertTrue((self.run_dir / "evidence" / "manifest-summary.json").exists())
        self.assertTrue((self.run_dir / "evidence" / "anchors.json").exists())
        self.assertTrue((self.run_dir / "evidence" / "view").is_dir())

    def test_snapshot_hash_is_deterministic_and_content_bound(self):
        first = ingest_snapshot(self.run_dir, self.source, limits={"max_files": 100})
        second = ingest_snapshot(self.run_dir, self.source, limits={"max_files": 100})
        self.assertEqual(first["input_snapshot_id"], second["input_snapshot_id"])
        self.assertEqual(first["snapshot_hash"], second["snapshot_hash"])
        (self.source / "plain.txt").write_text("changed\n")
        third = ingest_snapshot(self.run_dir, self.source, limits={"max_files": 100})
        self.assertNotEqual(first["snapshot_hash"], third["snapshot_hash"])

    def test_file_count_limit_is_enforced(self):
        with self.assertRaises(Exception):
            ingest_snapshot(self.run_dir, self.source, limits={"max_files": 1})

    def test_legacy_reference_stays_unverified(self):
        snapshot = ingest_snapshot(self.run_dir, self.source, limits={"max_files": 100})
        ref = snapshot["legacy_ref"](
            {"relative_path": "notes.md", "locator": "line 2", "excerpt_or_value": "line two"}
        )
        self.assertEqual(ref["locator_type"], "legacy")
        self.assertEqual(ref["verification"], "unverified")
        self.assertIsNone(ref.get("anchor_id"))
        self.assertIsNone(ref.get("source_hash"))

    def test_text_over_byte_cap_is_not_parsed(self):
        # G05: the byte cap is applied before the extractor reads the file;
        # an over-cap file is honestly unsupported, never silently truncated.
        snapshot = ingest_snapshot(
            self.run_dir, self.source,
            limits={"max_files": 100, "max_bytes_per_file": 16},
        )
        by_path = {item["relative_path"]: item for item in snapshot["manifest"]["files"]}
        plain = by_path["plain.txt"]
        self.assertEqual(plain["parse_status"], "unsupported")
        self.assertIn("byte cap", " ".join(plain["coverage_limitations"]))
        self.assertFalse(
            any(a["file_id"] == plain["file_id"] for a in snapshot["anchors"].values())
        )

    def test_csv_stops_at_row_cap_and_declares_truncation(self):
        with (self.source / "big.csv").open("w") as handle:
            handle.write("name,amount\n")
            for index in range(10):
                handle.write(f"row{index},{index}\n")
        snapshot = ingest_snapshot(
            self.run_dir, self.source,
            limits={"max_files": 100, "max_csv_rows": 2},
        )
        by_path = {item["relative_path"]: item for item in snapshot["manifest"]["files"]}
        record = by_path["big.csv"]
        self.assertEqual(record["rows"], 2)
        self.assertIn("further rows were not parsed", " ".join(record["coverage_limitations"]))
        anchors = [a for a in snapshot["anchors"].values() if a["file_id"] == record["file_id"]]
        self.assertEqual(len(anchors), 2)

    def test_csv_over_byte_cap_is_not_parsed(self):
        with (self.source / "wide.csv").open("w") as handle:
            handle.write("name,amount\n" + "x" * 100 + ",1\n")
        snapshot = ingest_snapshot(
            self.run_dir, self.source,
            limits={"max_files": 100, "max_bytes_per_file": 32},
        )
        by_path = {item["relative_path"]: item for item in snapshot["manifest"]["files"]}
        record = by_path["wide.csv"]
        self.assertEqual(record["parse_status"], "unsupported")
        self.assertIn("csv extractor byte cap", " ".join(record["coverage_limitations"]))


if __name__ == "__main__":
    unittest.main()
