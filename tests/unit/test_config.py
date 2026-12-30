import copy
import json
import tempfile
import unittest
from pathlib import Path

from arena.config import ConfigError, default_config, load_config, select_workers


class ConfigTests(unittest.TestCase):
    def test_defaults_enable_four_workers_without_model_override(self):
        config = default_config()
        self.assertEqual(list(config.agents), ["claude", "codex", "agy", "opencode"])
        self.assertTrue(all(agent.enabled for agent in config.agents.values()))
        self.assertEqual(config.max_concurrency, 4)
        self.assertEqual(config.model_policy, "inherit")
        self.assertIsNone(config.model_override)
        self.assertEqual(config.timeouts.setup, 300)
        self.assertEqual(config.timeouts.agent, 900)
        self.assertEqual(config.timeouts.verification, 300)
        self.assertEqual(config.input_max_bytes, 1024**3)
        self.assertEqual(config.input_max_files, 2000)

    def test_quick_workers_require_two_distinct_enabled_ids(self):
        config = default_config()
        config.quick_workers = ["claude", "claude"]
        with self.assertRaises(ConfigError):
            config.validate()
        config.quick_workers = ["claude", "missing"]
        with self.assertRaises(ConfigError):
            config.validate()
        config.quick_workers = ["claude", "codex"]
        config.validate()

    def test_quick_selection_uses_configured_pair_then_rotates(self):
        config = default_config()
        config.quick_workers = ["claude", "codex"]
        self.assertEqual(select_workers(config, quick=True, rotation=0), ["claude", "codex"])
        config.quick_workers = None
        self.assertEqual(select_workers(config, quick=True, rotation=0), ["claude", "codex"])
        self.assertEqual(select_workers(config, quick=True, rotation=1), ["codex", "agy"])

    def test_strict_allowlist_conflicts_with_denylist(self):
        config = default_config()
        config.environment_policy = "strict_allowlist"
        config.environment_allowlist = ["PATH", "HOME"]
        config.environment_denylist = ["GITHUB_TOKEN"]
        with self.assertRaises(ConfigError):
            config.validate()

    def test_secret_fields_are_rejected_from_loaded_config(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "config.json"
            path.write_text(json.dumps({"api_key": "must-not-load"}))
            with self.assertRaises(ConfigError):
                load_config(path)

    def test_three_dimensions_are_independent(self):
        config = default_config()
        config.race_type = "Mission"
        config.workspace_type = "Build"
        config.review_depth = "Standard"
        config.validate()
        self.assertEqual((config.race_type, config.workspace_type, config.review_depth), ("Mission", "Build", "Standard"))
        config.review_depth = "Deep"
        with self.assertRaises(ConfigError):
            config.validate()

    def test_invalid_timeout_and_limits_are_rejected(self):
        config = default_config()
        config.timeouts.agent = 0
        with self.assertRaises(ConfigError):
            config.validate()
        config = default_config()
        config.input_max_files = 0
        with self.assertRaises(ConfigError):
            config.validate()

    def test_model_override_requires_explicit_policy(self):
        config = default_config()
        config.model_override = "provider/model"
        with self.assertRaises(ConfigError):
            config.validate()
        config.model_policy = "override"
        config.validate()

    def test_deep_copy_is_independent(self):
        first = default_config()
        second = copy.deepcopy(first)
        second.agents["claude"].enabled = False
        self.assertTrue(first.agents["claude"].enabled)


if __name__ == "__main__":
    unittest.main()


class WorkspaceRootConfigTests(unittest.TestCase):
    def test_relative_workspace_root_is_rejected(self):
        from arena.config import config_from_dict
        with self.assertRaises(Exception):
            config_from_dict({"workspace_root": "relative/path"})

    def test_empty_workspace_root_is_rejected(self):
        from arena.config import config_from_dict
        with self.assertRaises(Exception):
            config_from_dict({"workspace_root": ""})
