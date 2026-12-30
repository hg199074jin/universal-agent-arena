import os
import stat
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

from arena.config import default_config, select_workers
from arena.workspaces import (
    IntegrityError,
    SetupError,
    freeze_workspace,
    prepare_build_workspaces,
    prepare_document_workspaces,
    verify_candidate,
)


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class DocumentWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "contract.md").write_text("Payment due within 30 days.\n")
        self.config = default_config()

    def tearDown(self):
        self.tmp.cleanup()

    def test_document_copies_are_independent_readonly_and_same_task(self):
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task\nAnalyze.")
        self.assertEqual(len(workspaces), len(select_workers(self.config)))
        task_hashes = {w.task_sha256 for w in workspaces.values()}
        self.assertEqual(len(task_hashes), 1)
        first = workspaces["claude"]
        self.assertNotEqual((first.cwd / "input/contract.md").stat().st_ino, (self.source / "contract.md").stat().st_ino)
        self.assertEqual(stat.S_IMODE((first.cwd / "input/contract.md").stat().st_mode), 0o444)
        self.assertEqual(stat.S_IMODE((first.cwd / "TASK.md").stat().st_mode), 0o444)
        (first.cwd / "input/contract.md").chmod(0o644)
        (first.cwd / "input/contract.md").write_text("changed")
        self.assertEqual((self.source / "contract.md").read_text(), "Payment due within 30 days.\n")

    def test_symlinks_are_rejected(self):
        try:
            (self.source / "link.md").symlink_to(self.source / "contract.md")
        except OSError:
            self.skipTest("symlink creation requires privileges on this platform")  # Windows without developer mode
        with self.assertRaises(IntegrityError):
            prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")

    @unittest.skipUnless(hasattr(os, "mkfifo"), "os.mkfifo is POSIX-only")
    def test_special_files_are_rejected(self):
        os.mkfifo(self.source / "pipe")
        with self.assertRaises(IntegrityError):
            prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")

    def test_file_count_limit_is_enforced(self):
        self.config.input_max_files = 1
        (self.source / "second.md").write_text("second")
        with self.assertRaises(IntegrityError):
            prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")

    def test_source_change_after_prepare_is_detected_at_freeze(self):
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")
        (self.source / "contract.md").write_text("changed after copy")
        with self.assertRaises(IntegrityError):
            freeze_workspace(workspaces["claude"])

    def test_worker_schema_is_available_readonly(self):
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")
        schema = workspaces["claude"].cwd / "worker-result.schema.json"
        self.assertTrue(schema.exists())
        self.assertEqual(stat.S_IMODE(schema.stat().st_mode), 0o444)
        self.assertIn('"schema_version"', schema.read_text())

    def test_opencode_permission_config_is_written(self):
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")
        config = (workspaces["opencode"].cwd / "opencode.jsonc").read_text()
        self.assertIn('"permissions"', config)
        self.assertIn('"shell"', config)
        self.assertIn('"deny"', config)

    def test_symlinked_output_dir_is_rejected_and_secret_not_copied(self):
        # CR-001: ws/output -> secret_dir must fail closed. os.walk follows the
        # symlinked ROOT itself, so freeze would copy the host secret tree into
        # the frozen snapshot (exfiltration by an untrusted sandboxed worker).
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")
        secret = self.root / "host-secret"
        secret.mkdir()
        (secret / "credentials.json").write_text('{"token": "TOP-SECRET"}')
        workspace = workspaces["claude"]
        (workspace.cwd / "output").rmdir()
        try:
            (workspace.cwd / "output").symlink_to(secret)
        except OSError:
            self.skipTest("symlink creation requires privileges on this platform")
        with self.assertRaises(IntegrityError):
            freeze_workspace(workspace)
        snapshots = list(workspace.archive_dir.glob("snapshot/**"))
        self.assertFalse(
            any(path.is_file() for path in snapshots),
            "secret content must never be copied into the snapshot",
        )

    @unittest.skipUnless(hasattr(os, "mkfifo"), "os.mkfifo is POSIX-only")
    def test_fifo_in_output_fails_closed_instead_of_hanging(self):
        # CR-001: cp/open on a FIFO blocks forever; freeze must lstat-reject it.
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")
        workspace = workspaces["claude"]
        os.mkfifo(workspace.cwd / "output" / "pipe")
        with self.assertRaises(IntegrityError):
            freeze_workspace(workspace)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "os.mkfifo is POSIX-only")
    def test_fifo_swapped_into_input_fails_closed_at_verify(self):
        # A worker replaces a prepared input file with a FIFO: re-hashing must
        # refuse it instead of blocking on open(). (The prepared input dir is
        # read-only, so the swap simulation first relaxes the directory bit.)
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")
        workspace = workspaces["claude"]
        target = workspace.cwd / "input" / "contract.md"
        (workspace.cwd / "input").chmod(0o755)
        target.chmod(0o644)
        target.unlink()
        os.mkfifo(target)
        with self.assertRaises(IntegrityError):
            freeze_workspace(workspace)


class BuildWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init")
        git(self.repo, "config", "user.name", "Test")
        git(self.repo, "config", "user.email", "test@example.com")
        (self.repo / "README.md").write_text("base\n")
        git(self.repo, "add", "README.md")
        git(self.repo, "commit", "-m", "base")
        self.config = default_config()

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_worktrees_share_explicit_head(self):
        head = git(self.repo, "rev-parse", "HEAD")
        workspaces = prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")
        self.assertEqual(len(workspaces), len(select_workers(self.config)))
        self.assertEqual({w.head for w in workspaces.values()}, {head})
        self.assertEqual(len({w.cwd for w in workspaces.values()}), len(select_workers(self.config)))

    def test_dirty_repo_is_rejected_by_default(self):
        (self.repo / "README.md").write_text("dirty\n")
        with self.assertRaises(IntegrityError):
            prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")

    def test_bootstrap_failure_marks_setup_failed(self):
        self.config.bootstrap_argv = [sys.executable, "-c", "raise SystemExit(3)"]
        with self.assertRaises(SetupError):
            prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")

    def test_untracked_files_are_included_in_frozen_snapshot(self):
        workspaces = prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")
        workspace = workspaces["codex"]
        (workspace.cwd / "new.txt").write_text("new file\n")
        frozen = freeze_workspace(workspace)
        self.assertTrue((frozen.snapshot_dir / "new.txt").exists())
        self.assertIn("new.txt", frozen.untracked_files)
        self.assertIn("new file", frozen.diff_path.read_text())

    def test_non_ascii_untracked_file_freezes_cleanly(self):
        # CR-020: without -z, git quotes non-ASCII paths
        # ("\"\\346\\226\\260\\345\\242\\236...\""), so a Chinese untracked name
        # broke ls-files parsing, the fingerprint and the diff. With -z the
        # real name freezes cleanly.
        workspaces = prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")
        workspace = workspaces["codex"]
        (workspace.cwd / "新增说明.md").write_text("中文说明\n", encoding="utf-8")
        frozen = freeze_workspace(workspace)
        self.assertIn("新增说明.md", frozen.untracked_files)
        self.assertTrue((frozen.snapshot_dir / "新增说明.md").exists())
        # git diff still quotePath-escapes the display name (cosmetic), but the
        # diff is produced and carries the real content.
        self.assertIn("中文说明", frozen.diff_path.read_text())

    def test_non_ascii_sensitive_untracked_file_is_refused(self):
        # CR-020: the quoted-name form ended in `.md"` / `.pem"` and slipped
        # past the SENSITIVE_SUFFIXES screen; with -z the suffix is visible.
        workspaces = prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")
        workspace = workspaces["claude"]
        (workspace.cwd / "密钥.pem").write_text("not a real key\n", encoding="utf-8")
        with self.assertRaises(IntegrityError):
            freeze_workspace(workspace)

    def test_independent_acceptance_failure_is_not_success(self):
        self.config.acceptance_argv = [sys.executable, "-c", "raise SystemExit(1)"]
        workspaces = prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")
        frozen = freeze_workspace(workspaces["claude"])
        verification = verify_candidate(frozen, self.config)
        self.assertEqual(verification["status"], "FAILED")
        self.assertFalse(verification["passed"])


class WorkspaceAclTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows ACL regression")
    def test_workspace_dirs_keep_acl_inheritance(self):
        # mkdir(mode=0o700) writes an explicit DACL on Windows that excludes the
        # current user and the Codex sandbox principals, so codex cannot write
        # output/ or the runner cannot read back result.json.
        from arena.workspaces import _private_mkdir

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "arena-test"
            _private_mkdir(root)
            _private_mkdir(root / "output")
            # icacls emits OEM/GBK bytes; compare as bytes to avoid decode errors.
            proc = subprocess.run(["icacls", str(root / "output")], capture_output=True)
            self.assertEqual(proc.returncode, 0)
            output = proc.stdout.decode("mbcs", errors="replace")
            self.assertIn("(I)", output, "workspace dir lost inherited ACEs")
            user = os.environ.get("USERNAME", "")
            self.assertIn(user, output, "current user missing from workspace ACL")

    @unittest.skipUnless(os.name == "posix", "POSIX permission bits only")
    def test_workspace_dirs_are_private_on_posix(self):
        from arena.workspaces import _private_mkdir

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp) / "arena-test"
            _private_mkdir(root)
            self.assertEqual(stat.S_IMODE(root.stat().st_mode), 0o700)


if __name__ == "__main__":
    unittest.main()


class ConfiguredWorkspaceRootTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "contract.md").write_text("Payment due within 30 days.\n")
        self.config = default_config()
        self.trusted_root = self.root / "trusted"
        self.trusted_root.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def test_document_workspaces_use_configured_root_and_leave_it_alive(self):
        self.config.workspace_root = str(self.trusted_root)
        workspaces = prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task")
        self.assertEqual(len(workspaces), len(select_workers(self.config)))
        self.assertTrue(self.trusted_root.exists())
        for worker in workspaces.values():
            self.assertIn(self.trusted_root.resolve(), worker.cwd.resolve().parents)
            self.assertTrue(worker.cwd.exists())

    def test_build_workspaces_use_configured_root(self):
        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "arena@example.com")
        git(repo, "config", "user.name", "Arena")
        (repo / "main.py").write_text("print('hi')\n")
        git(repo, "add", "main.py")
        git(repo, "commit", "-qm", "init")
        self.config.workspace_root = str(self.trusted_root)
        workspaces = prepare_build_workspaces(self.root / "runs", repo, self.config, "# Task")
        self.assertEqual(len(workspaces), len(select_workers(self.config)))
        self.assertTrue(self.trusted_root.exists())
        for worker in workspaces.values():
            self.assertIn(self.trusted_root.resolve(), worker.cwd.resolve().parents)
