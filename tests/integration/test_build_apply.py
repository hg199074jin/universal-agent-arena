"""BB05/BB-T12/T13: apply refuses dirty/head drift/expired; verified apply
records preimage + applied list; failure emits BUILD_APPLY_FAILED without rollback."""
import json
import subprocess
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
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class BuildApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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

    def test_failure_emits_failed_event_without_rollback(self):
        plan = self._plan()
        plan = {
            **plan,
            "files": ["module.py", "does-not-exist.py"],
            "patches": {**plan["patches"], "does-not-exist.py": "x = 1\n"},
        }
        with self.assertRaises(ApplyError):
            apply_plan(self.repo, plan, approve_apply(plan, reason="ok"), run_dir=self.run_dir)
        failed = self.run_dir / "apply" / plan["plan_hash"] / "BUILD_APPLY_FAILED.json"
        self.assertTrue(failed.exists())
        payload = json.loads(failed.read_text())
        self.assertFalse(payload["rollback_attempted"])
        self.assertEqual(payload["applied"], ["module.py"])
        events = [json.loads(line) for line in (self.run_dir / "events.jsonl").read_text().splitlines()]
        self.assertEqual(events[-1]["kind"], "BUILD_APPLY_FAILED")
