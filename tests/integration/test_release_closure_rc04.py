"""RC04 RED-GREEN: Build approval binds exact content and apply is safe.

The pre-closure code compared ``approval.plan_hash == plan.plan_hash`` without
recomputing anything, read a mutable plan.json, checked only ``..``/absolute
paths, ignored git return codes and could neither add nor delete files. These
tests fail on 5708fa4 and pass only when the plan content itself is the
approved object and every path/write is preflighted.
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.delivery.build_apply import (
    ApplyError,
    apply_plan,
    approve_apply,
    plan_apply,
    verify_apply,
)


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Rc04BuildApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Arena")
        git(self.repo, "config", "user.email", "arena@example.com")
        # newline="\n": fixtures must be byte-identical to what the plan hashes,
        # and Windows text mode would otherwise write CRLF.
        (self.repo / "module.py").write_text("VALUE = 1\n", newline="\n")
        (self.repo / "delete_me.py").write_text("OLD = 1\n", newline="\n")
        git(self.repo, "add", "module.py", "delete_me.py")
        git(self.repo, "commit", "-qm", "init")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.run_dir = self.root / "runs" / "run-rc04"

    def tearDown(self):
        self.tmp.cleanup()

    def _plan(self, *, files, patches, deletions=None, modes=None):
        return plan_apply(
            self.repo,
            files=files,
            patches=patches,
            deletions=deletions or [],
            modes=modes or {},
            expected_head=self.head,
        )

    def test_real_add_modify_delete_and_verify(self):
        plan = self._plan(
            files=["module.py", "new.py"],
            patches={"module.py": "VALUE = 2\n", "new.py": "NEW = True\n"},
            deletions=["delete_me.py"],
        )
        ops = {operation["path"]: operation["op"] for operation in plan["operations"]}
        self.assertEqual(ops, {"module.py": "modify", "new.py": "add", "delete_me.py": "delete"})
        approval = approve_apply(plan, reason="approved exact operations")
        result = apply_plan(self.repo, plan, approval, run_dir=self.run_dir)
        self.assertEqual(sorted(result["applied"]), ["delete_me.py", "module.py", "new.py"])
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 2\n")
        self.assertEqual((self.repo / "new.py").read_text(), "NEW = True\n")
        self.assertFalse((self.repo / "delete_me.py").exists())
        verified = verify_apply(
            self.repo, plan, run_dir=self.run_dir,
            acceptance_argv=[sys.executable, "-c", "import module; assert module.VALUE == 2"],
        )
        self.assertTrue(verified["verified"], verified)
        self.assertTrue(verified["acceptance"]["passed"])

    def test_tampered_patch_keeping_plan_hash_changes_nothing(self):
        plan = self._plan(files=["module.py"], patches={"module.py": "VALUE = 2\n"})
        tampered = {**plan, "patches": {"module.py": "VALUE = 666\n"}}
        # Even a "valid" approval for the original plan cannot authorise this.
        with self.assertRaises(ApplyError) as caught:
            approve_apply(tampered, reason="x")
        self.assertIn("plan_hash", str(caught.exception))
        approval = approve_apply(plan, reason="x")
        with self.assertRaises(ApplyError):
            apply_plan(self.repo, tampered, approval, run_dir=self.run_dir)
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 1\n")

    def test_plan_changed_after_approval_changes_nothing(self):
        plan = self._plan(files=["module.py"], patches={"module.py": "VALUE = 2\n"})
        approval = approve_apply(plan, reason="x")
        plan["patches"]["module.py"] = "VALUE = 3\n"
        with self.assertRaises(ApplyError):
            apply_plan(self.repo, plan, approval, run_dir=self.run_dir)
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 1\n")

    def test_malicious_paths_are_blocked_before_any_write(self):
        for bad in (
            ".git/config",
            "../outside.py",
            "/tmp/absolute.py",
            "C:\\windows\\evil.py",
            "a\\b.py",
            ".GIT/config",
            "nested/../../escape.py",
            "nul.txt",
        ):
            with self.subTest(path=bad), self.assertRaises(ApplyError):
                self._plan(files=[bad], patches={bad: "X = 1\n"})
        self.assertFalse((self.repo / ".git" / "config").read_text().startswith("X = 1"))

    def test_symlinked_parent_and_target_are_blocked(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "secret.py").write_text("SECRET = 1\n")
        try:
            os.symlink(outside, self.repo / "linkdir")
        except OSError as exc:  # Windows needs SeCreateSymbolicLinkPrivilege
            self.skipTest(f"symlinks unavailable here: {exc}")
        with self.assertRaises(ApplyError):
            self._plan(files=["linkdir/secret.py"], patches={"linkdir/secret.py": "PWN = 1\n"})
        os.symlink(outside / "secret.py", self.repo / "linkfile.py")
        with self.assertRaises(ApplyError):
            self._plan(files=["linkfile.py"], patches={"linkfile.py": "PWN = 1\n"})
        self.assertEqual((outside / "secret.py").read_text(), "SECRET = 1\n")

    def test_binary_and_symlink_targets_block_at_plan_time(self):
        (self.repo / "blob.bin").write_bytes(b"\x00\x01\x02")
        git(self.repo, "add", "blob.bin")
        git(self.repo, "commit", "-qm", "binary")
        self.head = git(self.repo, "rev-parse", "HEAD")
        with self.assertRaises(ApplyError) as caught:
            self._plan(files=["blob.bin"], patches={"blob.bin": "text\n"})
        self.assertIn("BLOCKED", str(caught.exception))

    def test_preimage_records_old_bytes_hash_and_mode_not_new(self):
        old_hash = sha("VALUE = 1\n")
        plan = self._plan(files=["module.py"], patches={"module.py": "VALUE = 2\n"})
        apply_plan(self.repo, plan, approve_apply(plan, reason="x"), run_dir=self.run_dir)
        index = json.loads(
            (self.run_dir / "apply" / plan["plan_hash"] / "preimage" / "preimage-index.json").read_text()
        )
        record = index["operations"]["module.py"]
        self.assertEqual(record["old_sha256"], old_hash)
        self.assertEqual(record["old_sha256"], plan["operations"][0]["old_sha256"])
        preimage = self.run_dir / "apply" / plan["plan_hash"] / "preimage" / "module.py"
        self.assertEqual(preimage.read_text(), "VALUE = 1\n")
        if os.name != "nt":  # POSIX mode bits are not enforced on Windows
            self.assertEqual(stat.S_IMODE(preimage.stat().st_mode), 0o600)

    def test_empty_plan_is_refused_unless_explicitly_no_changes(self):
        with self.assertRaises(ApplyError) as caught:
            plan_apply(self.repo, files=[], patches={}, expected_head=self.head)
        self.assertIn("empty plan", str(caught.exception))
        explicit = plan_apply(
            self.repo, files=[], patches={}, expected_head=self.head, allow_empty=True
        )
        self.assertTrue(explicit["no_changes"])
        approval = approve_apply(explicit, reason="no changes")
        with self.assertRaises(ApplyError):
            apply_plan(self.repo, explicit, approval, run_dir=self.run_dir)


class Rc04CliGateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Arena")
        git(self.repo, "config", "user.email", "arena@example.com")
        (self.repo / "module.py").write_text("VALUE = 1\n")
        git(self.repo, "add", "module.py")
        git(self.repo, "commit", "-qm", "init")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *, workspace_type="Build", state="JUDGING", blind="SEALED"):
        from arena.manifest import create_run

        run = create_run(self.root, task_sha256="a" * 64, workspace_type=workspace_type)
        run.manifest["run_state"] = state
        run.manifest["blind_state"] = blind
        run.manifest["source_root"] = str(self.repo)
        run.save_manifest()
        return run

    def _cli(self, run, *args):
        env = {"PYTHONPATH": str(Path(__file__).resolve().parents[2] / "scripts"), "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", ""))}
        return subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[2] / "scripts" / "arena.py"),
             "apply", run.manifest["run_id"], "--repo", str(self.repo), "--root", str(self.root), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=60,
        )

    def test_unrevealed_build_run_is_refused(self):
        run = self._run(state="JUDGING", blind="SEALED")
        result = self._cli(run, "--mode", "plan")
        self.assertEqual(result.returncode, 2)
        self.assertIn("revealed terminal", result.stdout)
        self.assertFalse((run.run_dir / "apply" / "plan.json").exists())

    def test_non_build_run_is_refused(self):
        run = self._run(workspace_type="Document", state="COMPLETED", blind="REVEALED")
        result = self._cli(run, "--mode", "plan")
        self.assertEqual(result.returncode, 2)
        self.assertIn("only available for Build", result.stdout)

    def test_unknown_binding_is_not_a_plan_source(self):
        run = self._run(state="COMPLETED", blind="REVEALED")
        result = self._cli(run, "--mode", "plan")
        self.assertEqual(result.returncode, 2)
        self.assertIn("winner binding", result.stdout.lower())

    def test_operator_plan_requires_content(self):
        run = self._run(state="COMPLETED", blind="REVEALED")
        result = self._cli(run, "--mode", "plan", "--operator-plan")
        self.assertEqual(result.returncode, 2)
        self.assertIn("empty operator plan", result.stdout)


if __name__ == "__main__":
    unittest.main()
