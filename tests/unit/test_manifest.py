import json
import os
import stat
import tempfile
import unittest
from pathlib import Path

from arena.manifest import create_run, update_public_status, update_worker_status


class ManifestTests(unittest.TestCase):
    def test_create_run_writes_private_manifest_and_anonymous_public_status(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="a" * 64, workspace_type="Document")
            self.assertTrue(run.manifest_path.exists())
            self.assertTrue(run.public_status_path.exists())
            manifest = json.loads(run.manifest_path.read_text())
            public = json.loads(run.public_status_path.read_text())
            self.assertEqual(manifest["task_sha256"], "a" * 64)
            self.assertNotIn("blind_map", manifest)
            self.assertNotIn("claude", public["workers"])
            self.assertEqual(set(public["workers"]), {"A", "B", "C", "D"})
            if os.name == "posix":  # POSIX permission bits do not exist on Windows
                self.assertEqual(stat.S_IMODE(run.manifest_path.stat().st_mode), 0o600)
                self.assertEqual(stat.S_IMODE(run.run_dir.stat().st_mode), 0o700)

    def test_public_status_never_contains_worker_identity_or_private_paths(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="b" * 64, workspace_type="Build")
            update_worker_status(run, "claude", status="RUNNING")
            update_public_status(run, state="RUNNING")
            public = json.loads(run.public_status_path.read_text())
            text = json.dumps(public)
            self.assertNotIn("claude", text)
            self.assertNotIn("codex", text)
            self.assertNotIn("manifest.json", text)
            self.assertNotIn(str(run.run_dir), text)

    def test_atomic_update_leaves_valid_json(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="c" * 64, workspace_type="Document")
            for index in range(20):
                update_public_status(run, state="RUNNING", heartbeat=index)
            public = json.loads(run.public_status_path.read_text())
            self.assertEqual(public["heartbeat"], 20)
            self.assertFalse(list(run.run_dir.glob("*.tmp")))

    def test_manifest_update_preserves_mode(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run = create_run(Path(tmp), task_sha256="d" * 64, workspace_type="Document")
            before = stat.S_IMODE(run.manifest_path.stat().st_mode)
            run.manifest["heartbeat"] = 1
            run.save_manifest()
            self.assertEqual(stat.S_IMODE(run.manifest_path.stat().st_mode), before)


if __name__ == "__main__":
    unittest.main()
