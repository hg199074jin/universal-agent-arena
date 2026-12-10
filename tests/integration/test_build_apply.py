"""BB05/BB-T12/T13: apply refuses dirty/head drift/expired/mismatched bindings;
verified apply records preimage + applied list; failure emits BUILD_APPLY_FAILED
without rollback (Winner + isolated worktree + recovery evidence preserved)."""
import json
import subprocess
import os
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


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout.strip()


class BuildApplyTests(unittest.TestCase):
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
        self.run_dir = self.root / "runs" / "run-1"

    def tearDown(self):
        self.tmp.cleanup()

    def _plan(self):
        head = git(self.repo, "rev-parse", "HEAD")
        return plan_apply(
            self.repo,
            files=["module.py"],
            patches={"module.py": "VALUE = 2\n"},
            expected_head=head,
        )

    def test_dirty_repo_refuses_apply(self):
        plan = self._plan()
        (self.repo / "other.txt").write_text("dirty\n")
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, plan, {**approve_apply(plan, reason="ok"), "plan_hash": plan["plan_hash"]}, run_dir=self.run_dir)
        self.assertIn("dirty", str(ctx.exception))

    def test_head_drift_refuses_apply(self):
        plan = self._plan()
        (self.repo / "module.py").write_text("VALUE = 2\n")
        git(self.repo, "add", "module.py")
        git(self.repo, "commit", "-qm", "drift")
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, plan, {**approve_apply(plan, reason="ok"), "plan_hash": plan["plan_hash"]}, run_dir=self.run_dir)
        self.assertIn("head_drift", str(ctx.exception))

    def test_unapproved_refuses_apply(self):
        plan = self._plan()
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, plan, {"approved": False, "plan_hash": plan["plan_hash"]}, run_dir=self.run_dir)
        self.assertIn("unapproved", str(ctx.exception))

    def test_verified_apply_records_preimage_and_applied_list(self):
        plan = self._plan()
        approval = approve_apply(plan, reason="operator approved")
        result = apply_plan(self.repo, plan, approval, run_dir=self.run_dir)
        self.assertEqual(result["step"], "apply")
        self.assertEqual(result["applied"], ["module.py"])
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 2\n")
        self.assertTrue((self.run_dir / "apply" / plan["plan_hash"] / "preimage" / "module.py").exists())
        log = (self.run_dir / "apply" / plan["plan_hash"] / "applied.jsonl").read_text()
        self.assertIn("module.py", log)
        verified = verify_apply(self.repo, plan, run_dir=self.run_dir)
        self.assertEqual(verified["step"], "verify")
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["mismatches"], [])

    def test_verify_apply_accepts_repo_as_str(self):
        # Round-3 P1-4: the web layer passes manifest source_root (a str); a
        # non-empty plan used to raise TypeError on `repo / relative`.
        plan = self._plan()
        apply_plan(self.repo, plan, approve_apply(plan, reason="ok"), run_dir=self.run_dir)
        verified = verify_apply(str(self.repo), plan, run_dir=self.run_dir)
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["mismatches"], [])

    def test_tampered_plan_is_refused_before_any_write(self):
        plan = self._plan()
        tampered = {
            **plan,
            "files": ["module.py", "does-not-exist.py"],
            "patches": {**plan["patches"], "does-not-exist.py": "x = 1\n"},
        }
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, tampered, approve_apply(plan, reason="ok"), run_dir=self.run_dir)
        self.assertIn("plan_hash", str(ctx.exception))
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 1\n")
        self.assertFalse((self.repo / "does-not-exist.py").exists())
        self.assertFalse(
            (self.run_dir / "apply" / plan["plan_hash"] / "BUILD_APPLY_FAILED.json").exists()
        )
        self.assertFalse((self.run_dir / "apply" / plan["plan_hash"] / "applied.jsonl").exists())


class ApprovalBindingTests(unittest.TestCase):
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
        self.run_dir = self.root / "runs" / "run-1"
        head = git(self.repo, "rev-parse", "HEAD")
        self.plan = plan_apply(
            self.repo, files=["module.py"], patches={"module.py": "VALUE = 2\n"}, expected_head=head
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_approval_from_a_different_repo_is_refused(self):
        other = self.root / "other-repo"
        other.mkdir()
        git(other, "init", "-q")
        approval = {**approve_apply(self.plan, reason="ok"), "repo": str(other)}
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, self.plan, approval, run_dir=self.run_dir)
        self.assertIn("different repo", str(ctx.exception))

    def test_approval_target_head_mismatch_is_refused(self):
        approval = {**approve_apply(self.plan, reason="ok"), "target_head": "0" * 40}
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, self.plan, approval, run_dir=self.run_dir)
        self.assertIn("different target HEAD", str(ctx.exception))

    def test_approval_without_binding_fields_is_refused(self):
        # P2-1: a record that omits repo/git_common_dir/target_head is refused
        # fail-closed, not silently skipped.
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(
                self.repo, self.plan,
                {"approved": True, "plan_hash": self.plan["plan_hash"], "expires_at": "2999-01-01T00:00:00Z"},
                run_dir=self.run_dir,
            )
        self.assertIn("binding fields", str(ctx.exception))

    def test_git_common_dir_binding_is_absolute(self):
        approval = approve_apply(self.plan, reason="ok")
        self.assertTrue(Path(approval["git_common_dir"]).is_absolute())
        # Same repo, same binding: apply proceeds.
        result = apply_plan(self.repo, self.plan, approval, run_dir=self.run_dir)
        self.assertEqual(result["applied"], ["module.py"])

    def test_expired_approval_is_refused(self):
        from datetime import datetime, timedelta, timezone

        approval = approve_apply(self.plan, reason="ok", approval_ttl_hours=-1)
        with self.assertRaises(ApplyError) as ctx:
            apply_plan(self.repo, self.plan, approval, run_dir=self.run_dir)
        self.assertIn("expired", str(ctx.exception))

    def test_events_use_applied_and_verified_kinds(self):
        approval = approve_apply(self.plan, reason="operator")
        apply_plan(self.repo, self.plan, approval, run_dir=self.run_dir)
        verify_apply(self.repo, self.plan, run_dir=self.run_dir)
        events = [json.loads(line)["kind"] for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        self.assertIn("BUILD_APPLY_APPLIED", events)
        self.assertIn("BUILD_APPLY_VERIFIED", events)
        self.assertNotIn("BUILD_APPLY_APPLY", events)
        self.assertNotIn("BUILD_APPLY_VERIFY", events)

    def test_mid_apply_failure_preserves_winner_content_and_recovery_evidence(self):
        # A real write failure after the first file: the applied file keeps the
        # approved content, the unwritten path is reported, no rollback occurs.
        if os.name == "nt":
            # Windows still writes into a directory after chmod(0o500): the
            # read-only attribute does not deny writes the way rm -w does, so
            # there is no mid-apply failure to observe.
            self.skipTest("directory write-denial is POSIX-only")
        blocked = self.repo / "zz-blocked"
        blocked.mkdir()
        plan = plan_apply(
            self.repo,
            files=["module.py", "zz-blocked/x.py"],
            patches={"module.py": "VALUE = 2\n", "zz-blocked/x.py": "x = 1\n"},
            expected_head=git(self.repo, "rev-parse", "HEAD"),
        )
        blocked.chmod(0o500)
        try:
            with self.assertRaises(ApplyError):
                apply_plan(self.repo, plan, approve_apply(plan, reason="ok"), run_dir=self.run_dir)
        finally:
            blocked.chmod(0o700)
        failed = self.run_dir / "apply" / plan["plan_hash"] / "BUILD_APPLY_FAILED.json"
        self.assertTrue(failed.exists())
        payload = json.loads(failed.read_text())
        self.assertEqual(payload["applied"], ["module.py"])
        self.assertEqual(payload["failed_path"], "zz-blocked/x.py")
        self.assertIn("zz-blocked/x.py", payload["not_applied"])
        self.assertFalse(payload["rollback_attempted"])
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 2\n")
        self.assertFalse((self.repo / "zz-blocked" / "x.py").exists())
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["kind"], "BUILD_APPLY_FAILED")


class CliApplyTests(unittest.TestCase):
    """The CLI is the honest five-way path: plan persists, apply never
    auto-approves, verify compares hashes (P0-2 closure)."""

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
        (self.root / "runs" / "run-1").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        env = {"PYTHONPATH": str(Path(__file__).resolve().parents[2] / "scripts"), "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", ""))}
        return subprocess.run(
            [sys.executable, str(Path(__file__).resolve().parents[2] / "scripts" / "arena.py"), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=60,
        )

    def test_plan_then_apply_requires_persisted_approval(self):
        plan = self.cli(
            "apply", "run-1", "--repo", str(self.repo), "--mode", "plan",
            "--operator-plan",
            "--files", "module.py", "--patch", "module.py=VALUE = 2\n", "--root", str(self.root),
        )
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertTrue((self.root / "runs" / "run-1" / "apply" / "plan.json").exists())
        # --mode apply without an approval record is refused (no auto-approve).
        refused = self.cli(
            "apply", "run-1", "--repo", str(self.repo), "--mode", "apply", "--root", str(self.root),
        )
        self.assertEqual(refused.returncode, 2)
        self.assertIn("unapproved", refused.stdout)
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 1\n")

    def test_approve_apply_verify_roundtrip(self):
        base = ["apply", "run-1", "--repo", str(self.repo), "--root", str(self.root)]
        self.assertEqual(self.cli(*base, "--mode", "plan", "--operator-plan", "--files", "module.py", "--patch", "module.py=VALUE = 2\n").returncode, 0)
        self.assertEqual(self.cli(*base, "--mode", "approve", "--reason", "operator").returncode, 0)
        applied = self.cli(*base, "--mode", "apply")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertEqual((self.repo / "module.py").read_text(), "VALUE = 2\n")
        verified = self.cli(*base, "--mode", "verify")
        self.assertEqual(verified.returncode, 0, verified.stdout)
        payload = json.loads(verified.stdout)
        self.assertTrue(payload["verified"])
