"""C03/C-T08..T10: pack parse safety, hash freezing, version immutability,
six built-in packs executable."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.taskpacks.loader import (
    PackError,
    compute_pack_hash,
    import_pack,
    parse_pack_yaml,
    validate_pack,
)

ROOT = Path(__file__).resolve().parents[3]
BUILTIN = ROOT / "packs"


class PackParseTests(unittest.TestCase):
    def test_json_subset_yaml_parses(self):
        doc = parse_pack_yaml(json.dumps({"id": "p1", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}))
        self.assertEqual(doc["id"], "p1")

    def test_dangerous_yaml_markers_rejected(self):
        for marker in ("!!python", "&anchor", "*alias", "---"):
            with self.assertRaises(PackError):
                parse_pack_yaml('{"id": "p", ' + marker + ': 1}')

    def test_unknown_core_version_fails_closed(self):
        with self.assertRaises(PackError):
            validate_pack({"id": "p", "version": "1.0.0", "min_core_version": "9.9.9", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}, Path("/nonexistent"))

    def test_missing_required_fields_rejected(self):
        with self.assertRaises(PackError):
            validate_pack({"id": "p"}, Path("/nonexistent"))


class BuiltinPackTests(unittest.TestCase):
    def test_six_builtin_packs_validate_and_hash_freeze(self):
        hashes = {}
        for pack_dir in sorted(BUILTIN.iterdir()):
            doc = json.loads((pack_dir / "1.0.0" / "pack.yaml").read_text())
            validate_pack(doc, pack_dir / "1.0.0")
            hashes[pack_dir.name] = compute_pack_hash(pack_dir / "1.0.0")
            # typical + counter fixtures and templates exist
            self.assertTrue((pack_dir / "1.0.0" / "fixtures" / "typical").is_dir())
            self.assertTrue((pack_dir / "1.0.0" / "fixtures" / "counter").is_dir())
            self.assertTrue((pack_dir / "1.0.0" / "output-templates" / "report.md").is_file())
            self.assertTrue((pack_dir / "1.0.0" / "golden-cases").is_dir())
            self.assertTrue((pack_dir / "1.0.0" / "oracle").is_dir())
        self.assertEqual(len(hashes), 6)
        # frozen hash: re-computation is deterministic
        again = compute_pack_hash(BUILTIN / "doc-issue-identification" / "1.0.0")
        self.assertEqual(again, hashes["doc-issue-identification"])


class ImportSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _payload(self, files):
        # JSON maps carry text; encode str values, pass bytes through.
        return json.dumps({name: (raw.decode() if isinstance(raw, bytes) else raw) for name, raw in files.items()}).encode()

    def test_zip_slip_and_executables_refused(self):
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload({"../evil.md": b"x"}))
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload({"script.sh": b"x"}))

    def test_fullmatch_rejects_traversal_ids(self):
        files = {
            "pack.yaml": json.dumps({"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}).encode(),
        }
        for bad_id in ("a/../../evil", "../p", "a:b"):
            with self.assertRaises(PackError):
                import_pack(self.root, pack_id=bad_id, version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))

    def test_duplicate_version_is_immutable(self):
        files = {
            "pack.yaml": json.dumps({"id": "p-dup", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}).encode(),
        }
        first = import_pack(self.root, pack_id="p-dup", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p-dup", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        self.assertEqual(first.name, "1.0.0")

    def test_malformed_pack_yaml_rejected_before_any_write(self):
        files = {
            "pack.yaml": '{"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r"}\n--extra',
            "task.md": "task",
        }
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p-fail", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        self.assertFalse((self.root / "packs" / "p-fail").exists())

    def test_empty_rubric_rejected(self):
        with self.assertRaises(PackError):
            validate_pack({"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "  "}, Path("/nonexistent"))

    def test_valid_external_import_requires_authorization_for_network(self):
        files = {
            "pack.yaml": json.dumps({"id": "p", "version": "1.0.0", "min_core_version": "1.5.0", "workspace_type": "Document", "roles": ["a"], "rubric": "r", "permissions": {"network": True, "shell": False}}).encode(),
            "task.md": b"task",
        }
        with self.assertRaises(PackError):
            import_pack(self.root, pack_id="p", version="1.0.0", source_ref="s", authorization_ref="", pack_bytes=self._payload(files))
        target = import_pack(self.root, pack_id="p", version="1.0.0", source_ref="s", authorization_ref="a", pack_bytes=self._payload(files))
        self.assertTrue((target / "task.md").is_file())


if __name__ == "__main__":
    unittest.main()
