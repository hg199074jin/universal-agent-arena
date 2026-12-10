"""BA01/BA-T02: anchors are stable, content-bound and resolve conservatively."""
import hashlib
import re
import tempfile
import unittest
from pathlib import Path

from arena.evidence.ingest import ingest_snapshot


class AnchorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.text = "\n".join(f"line-{i}" for i in range(1, 121)) + "\n"
        (self.source / "doc.md").write_text(self.text)
        self.run_dir = self.root / "runs" / "run-1"
        self.run_dir.mkdir(parents=True)
        self.snapshot = ingest_snapshot(self.run_dir, self.source, limits={"max_files": 100})

    def tearDown(self):
        self.tmp.cleanup()

    def test_anchor_ids_stable_shape_and_bound(self):
        anchors = self.snapshot["anchors"]
        self.assertTrue(anchors)
        for anchor_id, anchor in anchors.items():
            self.assertRegex(anchor_id, r"^A[0-9a-f]{16}$")
            self.assertEqual(anchor["input_snapshot_id"], self.snapshot["input_snapshot_id"])
            if anchor["locator_type"] != "legacy":
                self.assertRegex(anchor["source_hash"], r"^[0-9a-f]{64}$")
            self.assertIn(anchor["locator_type"], {"text", "file", "csv", "legacy"})
            self.assertIn("content_hash", anchor)
            self.assertIn("extractor_version", anchor)

    def test_text_anchor_content_hash_matches_excerpt(self):
        line_anchor = next(
            anchor for anchor in self.snapshot["anchors"].values() if anchor["locator_type"] == "text"
        )
        excerpt = line_anchor["excerpt_or_value"]
        self.assertEqual(line_anchor["content_hash"], hashlib.sha256(excerpt.encode()).hexdigest())

    def test_unknown_anchor_resolves_to_none(self):
        self.assertIsNone(self.snapshot["resolve_anchor"]("A" + "0" * 16))

    def test_make_evidence_ref_binds_anchor(self):
        anchor_id = next(iter(self.snapshot["anchors"]))
        ref = self.snapshot["make_evidence_ref"](anchor_id, excerpt="line-1")
        self.assertEqual(ref["anchor_id"], anchor_id)
        self.assertEqual(ref["input_snapshot_id"], self.snapshot["input_snapshot_id"])
        self.assertEqual(ref["locator_type"], self.snapshot["anchors"][anchor_id]["locator_type"])
        self.assertIn("ref_id", ref)
        self.assertIn("artifact_id", ref)
        self.assertIn("source_hash", ref)
        self.assertIn("extractor_version", ref)


if __name__ == "__main__":
    unittest.main()
