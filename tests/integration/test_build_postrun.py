"""BA05/BA-T11: Build post-run verification — cleanup gate, isolation, no auto-Apply."""
import os
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

from arena.config import default_config
from arena.verification import (
    cleanup_predicate,
    inject_acceptance_fixture,
    verify_candidate_isolated,
)
from arena.workspaces import prepare_build_workspaces


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class CleanupPredicateTests(unittest.TestCase):
    def test_alive_process_refuses(self):
        ok, reason = cleanup_predicate({"cleanup_verified": True, "pid": os.getpid()})
        self.assertFalse(ok)
        self.assertEqual(reason, "worker_process_still_alive")

    def test_unverified_cleanup_refuses(self):
        ok, reason = cleanup_predicate({"cleanup_verified": False, "pid": None})
        self.assertFalse(ok)
        self.assertEqual(reason, "cleanup_unverified")

    def test_verified_and_gone_accepts(self):
        ok, reason = cleanup_predicate({"cleanup_verified": True, "pid": None})
        self.assertTrue(ok)
        self.assertEqual(reason, "cleaned_up")


class FixtureIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.fixture = self.root / "fixtures"
        self.fixture.mkdir()
        (self.fixture / "acceptance.sh").write_text("#!/bin/sh\nexit 0\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_fixture_injected_only_into_verification_copy(self):
        repo = self.root / "repo"
        repo.mkdir()
        git(repo, "init", "-q")
        git(repo, "config", "user.email", "t@t")
        git(repo, "config", "user.name", "T")
        (repo / "main.py").write_text("print('hi')\n")
        git(repo, "add", "main.py")
        git(repo, "commit", "-qm", "init")
        config = default_config()
        config.acceptance_argv = [sys.executable, "-c", "print('ok')"]
        workspaces = prepare_build_workspaces(self.root / "runs", repo, config, "# Task")
        workspace = next(iter(workspaces.values()))
        result = verify_candidate_isolated(workspace, config, acceptance_fixture_dir=self.fixture)
        self.assertTrue(result["passed"])
        self.assertTrue(result["isolated_post_run"])
        self.assertEqual(result["fixture"]["files"], 1)
        # Frozen snapshot never carries the fixture (injection timing negative).
        leaked = [p for p in workspace.snapshot_dir.rglob("acceptance-fixtures") if p.exists()]
        self.assertEqual(leaked, [])


if __name__ == "__main__":
    unittest.main()
