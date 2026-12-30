import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from arena.config import AgentConfig, ConfigError, config_from_dict, default_config
from arena.preflight import (
    PreflightError,
    _check_agy,
    _check_claude,
    _check_codex,
    _check_opencode,
    _read_toml_scalar,
    _toml_top_level_head,
    _write_toml_scalar,
    preflight_passed,
    run_model_preflight,
)
from arena.runner import ADAPTERS


CODEX_SAMPLE = """\
service_tier = "default"
model_reasoning_effort = "high"
model = "gpt-5.5"
# a comment that must survive

[projects.'e:\\somewhere']
trust_level = "trusted"

[shell_environment_policy.set]
ANTHROPIC_MODEL = "mimo-v2.5-pro"
"""


class TomlScalarTests(unittest.TestCase):
    def test_read_finds_exact_key_not_prefixed_siblings(self):
        head, _ = _toml_top_level_head(CODEX_SAMPLE)
        self.assertEqual(_read_toml_scalar(head, "model"), "gpt-5.5")
        self.assertEqual(_read_toml_scalar(head, "model_reasoning_effort"), "high")
        self.assertIsNone(_read_toml_scalar(head, "missing"))

    def test_read_ignores_section_bodies(self):
        head, _ = _toml_top_level_head(CODEX_SAMPLE)
        self.assertIsNone(_read_toml_scalar(head, "ANTHROPIC_MODEL"))

    def test_write_replaces_value_and_keeps_comments_and_sections(self):
        head, tail = _toml_top_level_head(CODEX_SAMPLE)
        merged = _write_toml_scalar(head, tail, "model", "gpt-6.1-terra")
        self.assertIn('model = "gpt-6.1-terra"', merged)
        self.assertNotIn('"gpt-5.5"', merged)
        self.assertIn("# a comment that must survive", merged)
        self.assertIn("[projects.'e:\\somewhere']", merged)
        self.assertIn('ANTHROPIC_MODEL = "mimo-v2.5-pro"', merged)
        self.assertIn('model_reasoning_effort = "high"', merged)
        head2, tail2 = _toml_top_level_head(merged)
        self.assertEqual(_read_toml_scalar(head2, "model"), "gpt-6.1-terra")

    def test_write_inserts_missing_key_before_first_section(self):
        text = 'service_tier = "default"\n\n[projects.x]\ntrust_level = "trusted"\n'
        head, tail = _toml_top_level_head(text)
        merged = _write_toml_scalar(head, tail, "model", "gpt-6.1-terra")
        head2, _ = _toml_top_level_head(merged)
        self.assertEqual(_read_toml_scalar(head2, "model"), "gpt-6.1-terra")
        self.assertLess(merged.index('model = "gpt-6.1-terra"'), merged.index("[projects.x]"))

    def test_write_appends_when_no_sections(self):
        text = 'service_tier = "default"\n'
        head, tail = _toml_top_level_head(text)
        merged = _write_toml_scalar(head, tail, "reasoning_effort", "medium")
        self.assertIn('reasoning_effort = "medium"', merged)


class CodexCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "config.toml"
        self.path.write_text(CODEX_SAMPLE, encoding="utf-8")
        patcher = patch("arena.preflight.codex_config_path", return_value=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_match_reports_ok_without_write(self):
        before = self.path.read_text(encoding="utf-8")
        report = _check_codex({"model": "gpt-5.5", "reasoning_effort": "high"})
        self.assertEqual(report["status"], "ok")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_mismatch_is_fixed_with_backup(self):
        report = _check_codex({"model": "gpt-6.1-terra", "reasoning_effort": "medium"}, repair=True)
        self.assertEqual(report["status"], "fixed")
        self.assertEqual(sorted(report["changed"]), ["model", "model_reasoning_effort"])
        text = self.path.read_text(encoding="utf-8")
        head, _ = _toml_top_level_head(text)
        self.assertEqual(_read_toml_scalar(head, "model"), "gpt-6.1-terra")
        self.assertEqual(_read_toml_scalar(head, "model_reasoning_effort"), "medium")
        self.assertIn("# a comment that must survive", text)
        backups = list(self.tmp.name and Path(self.tmp.name).glob("config.toml.bak-preflight-*"))
        self.assertEqual(len(backups), 1)
        self.assertIn('model = "gpt-5.5"', backups[0].read_text(encoding="utf-8"))

    def test_mismatch_check_only_is_default_and_writes_nothing(self):
        before = self.path.read_text(encoding="utf-8")
        report = _check_codex({"model": "gpt-6.1-terra", "reasoning_effort": "medium"})
        self.assertEqual(report["status"], "mismatch")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)
        self.assertEqual(list(Path(self.tmp.name).glob("config.toml.bak-preflight-*")), [])

    def test_missing_config_file_is_error(self):
        self.path.unlink()
        report = _check_codex({"model": "gpt-6.1-terra"})
        self.assertEqual(report["status"], "error")


class AgyCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "settings.json"
        self.path.write_text(json.dumps({"trustedWorkspaces": ["C:\\Users\\x"], "model": "gemini-4-carbon-high"}), encoding="utf-8")
        patcher = patch("arena.preflight.agy_settings_path", return_value=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_match_reports_ok(self):
        self.assertEqual(_check_agy({"model": "gemini-4-carbon-high"})["status"], "ok")

    def test_mismatch_is_fixed_and_other_keys_survive(self):
        report = _check_agy({"model": "gemini-4-neon-medium"}, repair=True)
        self.assertEqual(report["status"], "fixed")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "gemini-4-neon-medium")
        self.assertEqual(data["trustedWorkspaces"], ["C:\\Users\\x"])
        self.assertEqual(len(list(Path(self.tmp.name).glob("settings.json.bak-preflight-*"))), 1)

    def test_missing_settings_file_is_error(self):
        self.path.unlink()
        self.assertEqual(_check_agy({"model": "gemini-4-neon-medium"})["status"], "error")


class RunPreflightTests(unittest.TestCase):
    def _config(self, expectations, codex_enabled=True, agy_enabled=True):
        config = default_config()
        config.agents = {
            "codex": AgentConfig(enabled=codex_enabled),
            "agy": AgentConfig(enabled=agy_enabled),
            "claude": AgentConfig(enabled=True),
        }
        config.model_expectations = expectations
        return config

    def test_empty_expectations_returns_empty_report(self):
        self.assertEqual(run_model_preflight(default_config()), {})

    def test_disabled_worker_expectation_is_skipped(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            missing = Path(tmp) / "none.toml"
            with patch("arena.preflight.codex_config_path", return_value=missing):
                report = run_model_preflight(self._config({"codex": {"model": "x"}}, codex_enabled=False))
        self.assertEqual(report["codex"]["status"], "skipped_disabled")

    def test_error_raises_preflight_error_with_report(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            missing = Path(tmp) / "none.toml"
            with patch("arena.preflight.codex_config_path", return_value=missing):
                config = self._config({"codex": {"model": "x"}})
                with self.assertRaises(PreflightError) as ctx:
                    run_model_preflight(config)
        self.assertEqual(ctx.exception.report["codex"]["status"], "error")

    def test_run_default_check_only_blocks_and_repair_opt_in_fixes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text('model = "old-model"\n')
            config = self._config({"codex": {"model": "new-model"}})
            with patch("arena.preflight.codex_config_path", return_value=path):
                with self.assertRaises(PreflightError) as ctx:
                    run_model_preflight(config)
                self.assertEqual(ctx.exception.report["codex"]["status"], "mismatch")
                self.assertIn('"old-model"', path.read_text(encoding="utf-8"))
                report = run_model_preflight(config, repair=True)
            self.assertEqual(report["codex"]["status"], "fixed")
            self.assertIn('"new-model"', path.read_text(encoding="utf-8"))

    def test_preflight_passed_logic(self):
        self.assertTrue(preflight_passed({"codex": {"status": "ok"}, "agy": {"status": "fixed"}}))
        self.assertFalse(preflight_passed({"codex": {"status": "error"}}))


class ClaudeCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "settings.json"
        self.path.write_text(json.dumps({"model": "stepfun/step-5[1m]", "env": {"ANTHROPIC_BASE_URL": "x"}}), encoding="utf-8")
        patcher = patch("arena.preflight.claude_settings_path", return_value=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def test_match_reports_ok(self):
        self.assertEqual(_check_claude({"model": "stepfun/step-5[1m]"})["status"], "ok")

    def test_mismatch_is_fixed_and_other_keys_survive(self):
        report = _check_claude({"model": "group/free-first"}, repair=True)
        self.assertEqual(report["status"], "fixed")
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["model"], "group/free-first")
        self.assertEqual(data["env"]["ANTHROPIC_BASE_URL"], "x")
        self.assertEqual(len(list(Path(self.tmp.name).glob("settings.json.bak-preflight-*"))), 1)

    def test_missing_file_is_error(self):
        self.path.unlink()
        self.assertEqual(_check_claude({"model": "x"})["status"], "error")


class OpenCodeCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "opencode.json"
        self.path.write_text(json.dumps({
            "model": "magpie/group/deepseek-pool",
            "providers": {"magpie": {"options": {"baseURL": "x"}}},
        }), encoding="utf-8")
        patcher = patch("arena.preflight.opencode_config_path", return_value=self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.tmp.cleanup()

    def expectation(self):
        return {"model": "magpie/group/deepseek-pool", "effort": "high"}

    def test_missing_variant_is_created(self):
        report = _check_opencode(self.expectation(), repair=True)
        self.assertEqual(report["status"], "fixed")
        self.assertIn("variant#high", report["changed"])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        variants = data["providers"]["magpie"]["models"]["group/deepseek-pool"]["variants"]
        self.assertEqual(variants, [{"id": "high", "body": {"reasoning_effort": "high"}}])
        self.assertEqual(data["providers"]["magpie"]["options"]["baseURL"], "x")

    def test_wrong_variant_body_is_repaired(self):
        self._check_opencode(self.expectation())  # create variant first
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data["providers"]["magpie"]["models"]["group/deepseek-pool"]["variants"][0]["body"] = {"reasoning_effort": "low"}
        self.path.write_text(json.dumps(data), encoding="utf-8")
        report = _check_opencode(self.expectation(), repair=True)
        self.assertEqual(report["changed"], ["variant#high"])
        variants = json.loads(self.path.read_text(encoding="utf-8"))["providers"]["magpie"]["models"]["group/deepseek-pool"]["variants"]
        self.assertEqual(variants[0]["body"]["reasoning_effort"], "high")

    def test_all_match_reports_ok_without_writes(self):
        self._check_opencode(self.expectation())
        before = self.path.read_text(encoding="utf-8")
        report = self._check_opencode(self.expectation())
        self.assertEqual(report["status"], "ok")
        self.assertEqual(self.path.read_text(encoding="utf-8"), before)

    def test_model_mismatch_is_fixed(self):
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data["model"] = "group/free-first"
        self.path.write_text(json.dumps(data), encoding="utf-8")
        report = _check_opencode(self.expectation(), repair=True)
        self.assertIn("model", report["changed"])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["model"], "magpie/group/deepseek-pool")

    def _check_opencode(self, expectation):
        return _check_opencode(expectation, repair=True)


class AdapterModelEffortTests(unittest.TestCase):
    def _config(self):
        return config_from_dict({
            "agents": {
                "claude": {"model": "stepfun/step-5[1m]", "effort": "medium"},
                "codex": {"model": "gpt-6.1-terra", "effort": "medium"},
                "agy": {"model": "gemini-4-neon-medium"},
                "opencode": {"model": "magpie/group/deepseek-pool", "effort": "high"},
            },
        })

    def test_claude_passes_model_and_effort(self):
        argv = ADAPTERS["claude"]().build_argv(Path("."), self._config(), "Document")
        self.assertEqual(argv[argv.index("--model") + 1], "stepfun/step-5[1m]")
        self.assertEqual(argv[argv.index("--effort") + 1], "medium")

    def test_codex_passes_reasoning_effort_as_config_override(self):
        argv = ADAPTERS["codex"]().build_argv(Path("."), self._config(), "Document")
        self.assertEqual(argv[argv.index("--model") + 1], "gpt-6.1-terra")
        self.assertIn('model_reasoning_effort="medium"', argv)

    def test_agy_passes_model_without_effort_flag(self):
        argv = ADAPTERS["agy"]().build_argv(Path("."), self._config(), "Document")
        self.assertEqual(argv[argv.index("--model") + 1], "gemini-4-neon-medium")
        self.assertNotIn("--effort", argv)

    def test_opencode_combines_effort_as_variant(self):
        argv = ADAPTERS["opencode"]().build_argv(Path("."), self._config(), "Document")
        self.assertEqual(argv[argv.index("--model") + 1], "magpie/group/deepseek-pool#high")

    def test_per_agent_model_overrides_global_policy(self):
        config = self._config()
        config.model_policy = "override"
        config.model_override = "global/model"
        argv = ADAPTERS["claude"]().build_argv(Path("."), config, "Document")
        self.assertEqual(argv[argv.index("--model") + 1], "stepfun/step-5[1m]")

    def test_no_model_means_no_model_args(self):
        config = config_from_dict({"agents": {"claude": {"enabled": True}}})
        argv = ADAPTERS["claude"]().build_argv(Path("."), config, "Document")
        self.assertNotIn("--model", argv)
        self.assertNotIn("--effort", argv)


class AgentFieldValidationTests(unittest.TestCase):
    def test_agent_model_and_effort_accepted(self):
        config = config_from_dict({"agents": {"claude": {"enabled": True, "model": "m", "effort": "medium"}}})
        self.assertEqual(config.agents["claude"].model, "m")

    def test_agent_unknown_field_rejected(self):
        with self.assertRaises(ConfigError):
            config_from_dict({"agents": {"claude": {"temperature": "0.2"}}})

    def test_agent_empty_model_rejected(self):
        with self.assertRaises(ConfigError):
            config_from_dict({"agents": {"claude": {"model": "  "}}})


class ExpectationValidationTests(unittest.TestCase):
    def _data(self, expectations):
        return {
            "agents": {"codex": {"enabled": True}, "claude": {"enabled": True}},
            "model_expectations": expectations,
        }

    def test_unknown_agent_is_rejected(self):
        with self.assertRaises(ConfigError):
            config_from_dict(self._data({"nope": {"model": "x"}}))

    def test_unknown_key_is_rejected(self):
        with self.assertRaises(ConfigError):
            config_from_dict(self._data({"codex": {"temperature": "0.2"}}))

    def test_empty_expectation_is_rejected(self):
        with self.assertRaises(ConfigError):
            config_from_dict(self._data({"codex": {}}))

    def test_valid_expectation_loads(self):
        config = config_from_dict(self._data({"codex": {"model": "gpt-6.1-terra", "reasoning_effort": "medium"}}))
        self.assertEqual(config.model_expectations["codex"]["model"], "gpt-6.1-terra")


class OpenCodeJsoncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.dir = Path(self.tmp.name)
        self.path = self.dir / "opencode.jsonc"
        self.path.write_text(
            """{
  // user comment must not break parsing
  "model": "magpie/group/deepseek-pool",
  "providers": {"magpie": {"options": {"baseURL": "x"},},},
}
""",
            encoding="utf-8",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_config_path_finds_jsonc_when_json_absent(self):
        import os
        from arena.preflight import opencode_config_path

        with patch.dict(os.environ, {"OPENCODE_CONFIG_DIR": str(self.dir)}):
            self.assertEqual(opencode_config_path(), self.path)

    def test_check_reads_jsonc_with_comments_and_trailing_commas(self):
        from arena.preflight import _check_opencode

        with patch("arena.preflight.opencode_config_path", return_value=self.path):
            report = _check_opencode({"model": "magpie/group/deepseek-pool", "effort": "high"}, repair=True)
        self.assertEqual(report["status"], "fixed")
        self.assertIn("variant#high", report["changed"])
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(data["providers"]["magpie"]["options"]["baseURL"], "x")


class BackupSafetyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "settings.json"
        self.path.write_text('{"model": "x"}\n', encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_is_owner_only_and_unique(self):
        import os
        from arena.preflight import _backup

        first = _backup(self.path)
        second = _backup(self.path)
        self.assertNotEqual(first, second)
        if os.name != "nt":
            self.assertEqual(first.stat().st_mode & 0o777, 0o600)
            self.assertEqual(second.stat().st_mode & 0o777, 0o600)
        self.assertEqual(first.read_text(encoding="utf-8"), self.path.read_text(encoding="utf-8"))
