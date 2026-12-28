"""Host-only Task Pack acceptance references and hash freezing."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.strategy.taskpacks import PackInjectionError, pack_worker_files, resolve_pack
from arena.taskpacks.loader import PackError, _validate_acceptance_files, load_acceptance_refs


class AcceptanceRefsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.pack = Path(self.tmp.name) / "pack"
        (self.pack / "acceptance").mkdir(parents=True)
        (self.pack / "fixtures").mkdir()
        (self.pack / "pack.yaml").write_text(json.dumps({
            "id": "p-acceptance",
            "version": "1.0.0",
            "min_core_version": "1.5.0",
            "workspace_type": "Document",
            "roles": ["worker"],
            "rubric": "evidence first",
            "delivery_strategy": "fusion",
            "acceptance_refs": ["acceptance/checklist.md"],
        }), encoding="utf-8")
        (self.pack / "acceptance" / "checklist.md").write_text(
            "# Acceptance\n- every finding cites an anchor\n- unknown stays unknown\n",
            encoding="utf-8",
        )
        (self.pack / "task-template.md").write_text("# Task\n", encoding="utf-8")
        (self.pack / "fixtures" / "ledger.md").write_text("synthetic\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_acceptance_refs_are_host_only_and_hash_frozen(self):
        doc = json.loads((self.pack / "pack.yaml").read_text(encoding="utf-8"))
        acceptance = load_acceptance_refs(self.pack, doc["acceptance_refs"])
        self.assertEqual(acceptance["files"][0]["path"], "acceptance/checklist.md")
        self.assertEqual(len(acceptance["hash"]), 64)
        worker_files = pack_worker_files(self.pack)
        self.assertNotIn("acceptance/checklist.md", worker_files)
        self.assertFalse(any(name.startswith("acceptance/") for name in worker_files))

    def test_traversal_and_sealed_refs_are_refused(self):
        for ref in ("../outside.md", "oracle/secret.md", "golden-cases/secret.md"):
            with self.subTest(ref=ref), self.assertRaises(PackError):
                load_acceptance_refs(self.pack, [ref])

    def test_missing_ref_is_refused(self):
        with self.assertRaises(PackError):
            load_acceptance_refs(self.pack, ["acceptance/missing.md"])

    def test_preview_payload_with_missing_acceptance_file_is_refused(self):
        with self.assertRaises(PackError):
            _validate_acceptance_files(
                [("pack.yaml", b"id: p-acceptance\nversion: 1.0.0\nacceptance_refs: [acceptance/missing.md]\n")],
                ["acceptance/missing.md"],
            )

    def test_resolve_pack_freezes_acceptance_without_worker_injection(self):
        root = Path(self.tmp.name) / "root"
        target = root / "packs" / "p-acceptance" / "1.0.0"
        target.parent.mkdir(parents=True)
        (self.pack / "pack.yaml").write_text(json.dumps({
            "id": "p-acceptance",
            "version": "1.0.0",
            "min_core_version": "1.5.0",
            "workspace_type": "Document",
            "roles": ["worker"],
            "rubric": "evidence first",
            "delivery_strategy": "fusion",
            "acceptance_refs": ["acceptance/checklist.md"],
        }), encoding="utf-8")
        import shutil
        shutil.copytree(self.pack, target)
        pack_dir, doc = resolve_pack(root, "p-acceptance@1.0.0")
        self.assertEqual(pack_dir, target)
        self.assertTrue(doc["acceptance"]["hash"])
        self.assertEqual(doc["delivery_strategy"], "fusion")
        self.assertNotIn("acceptance/checklist.md", pack_worker_files(pack_dir))

    def test_resolve_pack_wraps_missing_acceptance_error(self):
        root = Path(self.tmp.name) / "root-missing"
        target = root / "packs" / "p-acceptance" / "1.0.0"
        target.parent.mkdir(parents=True)
        import shutil
        shutil.copytree(self.pack, target)
        (target / "acceptance" / "checklist.md").unlink()
        with self.assertRaises(PackInjectionError):
            resolve_pack(root, "p-acceptance@1.0.0")


if __name__ == "__main__":
    unittest.main()
