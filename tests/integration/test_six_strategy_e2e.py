"""C04/C-T12: CLI/Web produce the same plan hash; packs CLI/CLI list sane."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"


def cli(*args):
    env = {"PYTHONPATH": str(SCRIPTS), "PATH": "/usr/bin:/bin"}
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "arena.py"), *args],
        capture_output=True, text=True, env=env, timeout=90,
    )


class CliStrategyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nDo X.\n")
        self.input = self.root / "input"
        self.input.mkdir()
        (self.input / "notes.md").write_text("notes\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_hash_format_and_strategy(self):
        result = cli("plan", "--task", str(self.task), "--input", str(self.input), "--strategy", "review", "--root", str(self.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(len(payload["plan_hash"]), 64)
        self.assertEqual(payload["strategy"], "review")

    def test_cli_and_web_share_the_same_plan_hash(self):
        """C-T01: same content inputs -> identical plan_hash through CLI
        and Web (both call strategy.planner.build_execution_plan)."""
        # The disposable plan path: compute input_hash the way CLI does for
        # Document (deterministic manifest hash of the input directory).
        import hashlib

        input_hash = hashlib.sha256(str(self.input.resolve()).encode()).hexdigest()
        web_plan = None
        from arena.strategy.planner import build_execution_plan

        web_plan = build_execution_plan(
            task_text=self.task.read_text(),
            input_hash=input_hash,
            workspace_type="Document",
            race_type=None,
            review_depth="Standard",
            strategy="race",
            permissions={},
            limits={},
            risk=None,
        )
        cli_result = cli("plan", "--task", str(self.task), "--input", str(self.input), "--root", str(self.root))
        self.assertEqual(cli_result.returncode, 0, cli_result.stderr)
        cli_plan = json.loads(cli_result.stdout)
        self.assertEqual(cli_plan["plan_hash"], web_plan["plan_hash"])
        self.assertEqual(cli_plan["policy_hash"], web_plan["policy_hash"])

    def test_packs_lists_builtin_six(self):
        result = cli("packs", "--root", str(self.root))
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        ids = {pack["pack_id"] for pack in payload["packs"]}
        self.assertEqual(
            ids,
            {"doc-issue-identification", "audit-report-review", "contract-risk", "financial-reconciliation", "code-requirement-impl", "code-arch-security-review"},
        )
