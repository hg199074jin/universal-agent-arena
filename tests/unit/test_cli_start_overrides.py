"""CR-013: ``arena start`` must not overwrite config review_depth/strategy/
workspace_type with argparse sentinel defaults.

A config that sets debate/Deep/Build must start without repeating flags, and
an explicit flag must still override the config.
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "arena.py"
FAKE = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"

# scripts/arena.py shares its name with the arena/ package; load the CLI
# module explicitly by file path.
_spec = importlib.util.spec_from_file_location("arena_cli_module", CLI)
arena_cli = importlib.util.module_from_spec(_spec)
sys.modules.setdefault("arena_cli_module", arena_cli)
_spec.loader.exec_module(arena_cli)

from arena.config import default_config  # noqa: E402


class StartOverrideUnitTests(unittest.TestCase):
    def _args(self, *extra):
        return arena_cli.build_parser().parse_args(
            ["start", "--task", "TASK.md", "--input", "in", *extra]
        )

    def test_parser_defaults_are_none(self):
        args = self._args()
        self.assertIsNone(args.workspace_type)
        self.assertIsNone(args.review_depth)
        self.assertIsNone(args.strategy)

    def test_config_values_survive_without_flags(self):
        config = default_config()
        config.strategy = "debate"
        config.review_depth = "Deep"
        config.workspace_type = "Build"
        workspace_type = arena_cli.apply_start_overrides(config, self._args())
        self.assertEqual(config.strategy, "debate")
        self.assertEqual(config.review_depth, "Deep")
        self.assertEqual(workspace_type, "Build")

    def test_explicit_flags_override_config(self):
        config = default_config()
        config.strategy = "debate"
        config.review_depth = "Deep"
        config.workspace_type = "Build"
        workspace_type = arena_cli.apply_start_overrides(
            config,
            self._args(
                "--strategy", "race",
                "--review-depth", "Standard",
                "--workspace-type", "Document",
            ),
        )
        self.assertEqual(config.strategy, "race")
        self.assertEqual(config.review_depth, "Standard")
        self.assertEqual(workspace_type, "Document")


class StartOverrideCliFlowTests(unittest.TestCase):
    """Full CLI start honoring (and overriding) a debate/Deep/Build config."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config_path = self.root / "config.json"
        self.config_path.write_text(json.dumps({
            "agents": {
                "claude": {"command": str(FAKE), "enabled": True},
                "codex": {"command": str(FAKE), "enabled": True},
            },
            "strategy": "debate",
            "review_depth": "Deep",
            "workspace_type": "Build",
            # Build candidates are eligible only with PASSED acceptance.
            "acceptance_argv": [sys.executable, "-c", "print('ok')"],
        }))
        # Build results must carry changed_files/tests or they are schema-invalid.
        os.environ["FAKE_BUILD"] = "1"

    def tearDown(self):
        os.environ.pop("FAKE_BUILD", None)
        self.tmp.cleanup()

    def cli(self, *args, check=True):
        result = subprocess.run(
            [sys.executable, str(CLI), *args, "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return result

    def _git(self, repo, *args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)

    def _prepare_build_repo(self):
        repo = self.root / "repo"
        repo.mkdir()
        self._git(repo, "init", "-q")
        self._git(repo, "config", "user.name", "Arena")
        self._git(repo, "config", "user.email", "arena@example.com")
        (repo / "module.py").write_text("def total(rows):\n    return sum(rows)\n")
        self._git(repo, "add", "module.py")
        self._git(repo, "commit", "-qm", "init")
        return repo

    def test_debate_deep_build_config_starts_without_repeated_flags(self):
        repo = self._prepare_build_repo()
        started = json.loads(self.cli(
            "start", "--task", str(self.task), "--input", str(repo),
            "--config", str(self.config_path),
        ).stdout)
        run_id = started["run_id"]
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["strategy"], "debate")
        self.assertEqual(manifest["review_depth"], "Deep")
        self.assertEqual(manifest["workspace_type"], "Build")
        final = json.loads(self.cli("wait", run_id, "--timeout", "240").stdout)
        self.assertEqual(final["state"], "AWAITING_JUDGE", final)

    def test_explicit_flags_override_the_config(self):
        started = json.loads(self.cli(
            "start", "--task", str(self.task), "--input", str(self.source),
            "--config", str(self.config_path),
            "--strategy", "race",
            "--review-depth", "Standard",
            "--workspace-type", "Document",
        ).stdout)
        run_id = started["run_id"]
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["strategy"], "race")
        self.assertEqual(manifest["review_depth"], "Standard")
        self.assertEqual(manifest["workspace_type"], "Document")
        final = json.loads(self.cli("wait", run_id, "--timeout", "120").stdout)
        self.assertEqual(final["state"], "AWAITING_JUDGE", final)


if __name__ == "__main__":
    unittest.main()
