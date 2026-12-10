"""T02: config precedence — explicit > ARENA_CONFIG > repo local > defaults."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from arena.config import ConfigError, default_config, resolve_config


class ConfigResolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write_config(self, name: str, max_concurrency: int) -> Path:
        path = self.root / name
        path.write_text(json.dumps({"max_concurrency": max_concurrency}))
        return path

    def test_default_when_nothing_configured(self):
        resolved = resolve_config(root=self.root, env={})
        self.assertEqual(resolved.source, "default")
        self.assertIsNone(resolved.path)
        self.assertEqual(resolved.config.max_concurrency, 4)

    def test_repo_local_beats_default(self):
        local = self.root / "config" / "agents.local.json"
        local.parent.mkdir()
        local.write_text(json.dumps({"max_concurrency": 3}))
        resolved = resolve_config(root=self.root, env={})
        self.assertEqual(resolved.source, "repo_local")
        self.assertEqual(resolved.config.max_concurrency, 3)

    def test_env_beats_repo_local(self):
        local = self.root / "config" / "agents.local.json"
        local.parent.mkdir()
        local.write_text(json.dumps({"max_concurrency": 3}))
        env_cfg = self.write_config("env.json", 2)
        resolved = resolve_config(root=self.root, env={"ARENA_CONFIG": str(env_cfg)})
        self.assertEqual(resolved.source, "env")
        self.assertEqual(resolved.config.max_concurrency, 2)

    def test_explicit_beats_env(self):
        env_cfg = self.write_config("env.json", 2)
        explicit = self.write_config("explicit.json", 1)
        resolved = resolve_config(explicit, root=self.root, env={"ARENA_CONFIG": str(env_cfg)})
        self.assertEqual(resolved.source, "explicit")
        self.assertEqual(resolved.config.max_concurrency, 1)

    def test_invalid_explicit_never_falls_back(self):
        bad = self.root / "bad.json"
        bad.write_text("{not json")
        with self.assertRaises(ConfigError):
            resolve_config(bad, root=self.root, env={"ARENA_CONFIG": str(self.write_config("env.json", 2))})

    def test_default_config_stays_pure(self):
        env_cfg = self.write_config("env.json", 2)
        local = self.root / "config" / "agents.local.json"
        local.parent.mkdir(exist_ok=True)
        local.write_text(json.dumps({"max_concurrency": 3}))
        old = os.environ.get("ARENA_CONFIG")
        os.environ["ARENA_CONFIG"] = str(env_cfg)
        try:
            self.assertEqual(default_config().max_concurrency, 4)
        finally:
            if old is None:
                os.environ.pop("ARENA_CONFIG", None)
            else:
                os.environ["ARENA_CONFIG"] = old


if __name__ == "__main__":
    unittest.main()
