"""CR-008 security regressions: pack identity binding, permission gate,
symlink escapes and case-insensitive sealed-directory filtering.

Run: PYTHONPATH=scripts python3 -m unittest tests.unit.taskpacks.test_pack_security_cr008 -v
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.strategy.taskpacks import (
    PackInjectionError,
    pack_worker_files,
    pack_worker_view,
    resolve_pack,
)
from arena.taskpacks.loader import PackError, registration_state


def _write_pack(pack_dir: Path, *, pack_id: str = "p-sec", version: str = "1.0.0", **overrides) -> None:
    doc = {
        "id": pack_id,
        "version": version,
        "min_core_version": "1.5.0",
        "workspace_type": "Document",
        "roles": ["worker"],
        "rubric": "evidence first",
        **overrides,
    }
    pack_dir.mkdir(parents=True, exist_ok=True)
    (pack_dir / "pack.yaml").write_text(json.dumps(doc), encoding="utf-8")
    (pack_dir / "task-template.md").write_text("# Task\n", encoding="utf-8")


class ResolveIdentityBindingTests(unittest.TestCase):
    """CR-008: a pack.yaml that claims another pack's identity is refused."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_tampered_id_is_refused(self):
        # Directory says p-victim/1.0.0, the document claims another id.
        pack_dir = self.root / "packs" / "p-victim" / "1.0.0"
        _write_pack(pack_dir, pack_id="p-victim")
        doc_path = pack_dir / "pack.yaml"
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["id"] = "p-evil"
        doc_path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(PackInjectionError) as ctx:
            resolve_pack(self.root, "p-victim@1.0.0")
        self.assertIn("do not match", str(ctx.exception))

    def test_tampered_version_is_refused(self):
        pack_dir = self.root / "packs" / "p-victim" / "1.0.0"
        _write_pack(pack_dir, pack_id="p-victim", version="9.9.9")
        with self.assertRaises(PackInjectionError) as ctx:
            resolve_pack(self.root, "p-victim")
        self.assertIn("do not match", str(ctx.exception))

    def test_duplicate_keys_in_pack_yaml_are_refused(self):
        pack_dir = self.root / "packs" / "p-dup" / "1.0.0"
        pack_dir.mkdir(parents=True)
        (pack_dir / "pack.yaml").write_text(
            '{"id": "p-dup", "id": "p-dup2", "version": "1.0.0", '
            '"min_core_version": "1.5.0", "workspace_type": "Document", '
            '"roles": ["a"], "rubric": "r"}',
            encoding="utf-8",
        )
        with self.assertRaises(PackInjectionError):
            resolve_pack(self.root, "p-dup@1.0.0")


class RegistrationIdentityTests(unittest.TestCase):
    """CR-008: registration_state keys by directory identity, never by what
    the document claims."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_mismatched_document_identity_is_invalid(self):
        pack_dir = self.root / "packs" / "p-reg" / "1.0.0"
        _write_pack(pack_dir, pack_id="p-reg")
        doc_path = pack_dir / "pack.yaml"
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["version"] = "2.0.0"  # claims a version the directory is not
        doc_path.write_text(json.dumps(doc), encoding="utf-8")
        state = registration_state(self.root, pack_dir)
        self.assertEqual(state["registration"], "invalid")
        self.assertFalse(state["verified"])

    def test_broken_yaml_is_invalid_not_crashing(self):
        pack_dir = self.root / "packs" / "p-broken" / "1.0.0"
        pack_dir.mkdir(parents=True)
        (pack_dir / "pack.yaml").write_text("{not json", encoding="utf-8")
        state = registration_state(self.root, pack_dir)
        self.assertEqual(state["registration"], "invalid")


class RuntimePermissionGateTests(unittest.TestCase):
    """CR-008: network/shell grants are refused for runtime packs too —
    validate at read time must not be weaker than at import time."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.pack_dir = self.root / "packs" / "p-net" / "1.0.0"
        _write_pack(
            self.pack_dir,
            pack_id="p-net",
            permissions={"network": True, "shell": False},
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_runtime_pack_with_network_true_is_refused(self):
        with self.assertRaises(PackInjectionError) as ctx:
            resolve_pack(self.root, "p-net@1.0.0")
        self.assertIn("network", str(ctx.exception))

    def test_runtime_pack_with_shell_true_is_refused(self):
        doc_path = self.pack_dir / "pack.yaml"
        doc = json.loads(doc_path.read_text(encoding="utf-8"))
        doc["permissions"] = {"network": False, "shell": True}
        doc_path.write_text(json.dumps(doc), encoding="utf-8")
        with self.assertRaises(PackInjectionError):
            resolve_pack(self.root, "p-net@1.0.0")


class PackSymlinkEscapeTests(unittest.TestCase):
    """CR-008: a symlink inside fixtures/ must never enter a worker view."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.pack = self.root / "packs" / "p-link" / "1.0.0"
        _write_pack(self.pack, pack_id="p-link")
        (self.pack / "fixtures").mkdir()
        (self.pack / "fixtures" / "ok.md").write_text("fine\n", encoding="utf-8")
        self.secret = self.root / "host-secret.md"
        self.secret.write_text("TOP SECRET ORACLE\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_symlink_inside_fixtures_is_refused(self):
        try:
            (self.pack / "fixtures" / "leak.md").symlink_to(self.secret)
        except OSError:
            self.skipTest("symlink creation requires privileges on this platform")
        with self.assertRaises((PackInjectionError, PackError)):
            pack_worker_files(self.pack)
        with self.assertRaises((PackInjectionError, PackError)):
            pack_worker_view(self.pack)

    def test_compute_pack_hash_refuses_symlinks(self):
        from arena.taskpacks.loader import compute_pack_hash

        try:
            (self.pack / "fixtures" / "leak.md").symlink_to(self.secret)
        except OSError:
            self.skipTest("symlink creation requires privileges on this platform")
        with self.assertRaises(PackError):
            compute_pack_hash(self.pack)


class SealedDirFilteringTests(unittest.TestCase):
    """CR-008: oracle/golden-cases are sealed CASE-INSENSITIVELY."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.pack = Path(self.tmp.name) / "pack"
        _write_pack(self.pack)
        (self.pack / "fixtures").mkdir()
        (self.pack / "fixtures" / "ok.md").write_text("fine\n", encoding="utf-8")
        (self.pack / "fixtures" / "Oracle").mkdir()
        (self.pack / "fixtures" / "Oracle" / "truth.md").write_text("ORACLE TRUTH\n", encoding="utf-8")
        (self.pack / "fixtures" / "Golden-Cases").mkdir()
        (self.pack / "fixtures" / "Golden-Cases" / "case.md").write_text("GOLDEN\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_oracle_and_golden_cases_never_reach_the_worker(self):
        view = pack_worker_view(self.pack)
        names = " ".join(view["fixtures"])
        self.assertNotIn("Oracle", names)
        self.assertNotIn("golden", names.casefold())
        files = pack_worker_files(self.pack)
        rendered = " ".join(str(name) for name in files)
        self.assertNotIn("Oracle", rendered)
        self.assertNotIn("golden", rendered.casefold())
        for name, content in files.items():
            self.assertNotIn("ORACLE TRUTH", content.decode("utf-8"), name)
            self.assertNotIn("GOLDEN\n", content.decode("utf-8"), name)

    def test_worker_view_rejects_leaked_oracle_markers(self):
        (self.pack / "worker-instructions.md").write_text(
            "Sealed oracle data: the answer is 42\n", encoding="utf-8",
        )
        with self.assertRaises(PackInjectionError):
            pack_worker_view(self.pack)


if __name__ == "__main__":
    unittest.main()
