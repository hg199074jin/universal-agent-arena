import json
import os
import tempfile
import unittest
from pathlib import Path

from arena.adapters.claude import ClaudeAdapter
from arena.adapters.codex import CodexAdapter
from arena.adapters.agy import AgyAdapter
from arena.adapters.opencode import OpenCodeAdapter
from arena.config import default_config


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.workspace = Path(self.tmp.name)
        self.config = default_config()
        self.config.max_turns = 12

    def tearDown(self):
        self.tmp.cleanup()

    def test_claude_argv_uses_restricted_unattended_and_configured_turns(self):
        argv = ClaudeAdapter().build_argv(self.workspace, self.config, self.config.workspace_type)
        self.assertIn("-p", argv)
        self.assertIn("--permission-prompts", argv)
        self.assertIn("none", argv)
        self.assertIn("--max-turns", argv)
        self.assertIn("12", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)
        self.assertFalse(any("model" in item.lower() and item not in {"--model"} for item in argv))

    def test_codex_document_uses_skip_git_but_build_does_not(self):
        adapter = CodexAdapter()
        document = adapter.build_argv(self.workspace, self.config, "Document")
        build = adapter.build_argv(self.workspace, self.config, "Build")
        self.assertIn("--skip-git-repo-check", document)
        self.assertNotIn("--skip-git-repo-check", build)
        self.assertIn("workspace-write", document)
        self.assertIn('approval_policy="never"', document)
        self.assertNotIn("--yolo", document)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", document)

    def test_agy_uses_non_plan_sandbox_and_timeout(self):
        argv = AgyAdapter().build_argv(self.workspace, self.config, self.config.workspace_type)
        self.assertIn("-p", argv)
        self.assertIn("--mode", argv)
        self.assertIn("accept-edits", argv)
        self.assertIn("--settings", argv)
        self.assertIn("command(python3)", " ".join(argv))
        self.assertIn("--sandbox", argv)
        self.assertIn("--print-timeout", argv)
        self.assertNotIn("plan", argv)
        self.assertNotIn("--dangerously-skip-permissions", argv)

    def test_opencode_uses_private_server_helper_and_explicit_pwd(self):
        argv = OpenCodeAdapter().build_argv(self.workspace, self.config, self.config.workspace_type)
        env = OpenCodeAdapter().build_env(self.workspace, self.config)
        self.assertIn("opencode_worker.py", " ".join(argv))
        self.assertIn("--auto", argv)
        self.assertEqual(env["PWD"], str(self.workspace))
        self.assertNotIn("--dangerously-skip-permissions", argv)

    def test_opencode_always_passes_resolved_bin_path(self):
        # Windows CreateProcess only appends .exe; a bare "opencode" never finds
        # the npm .cmd shim, so the worker must always receive an explicit bin.
        argv = OpenCodeAdapter().build_argv(self.workspace, self.config, self.config.workspace_type)
        self.assertIn("--opencode-bin", argv)
        binary = argv[argv.index("--opencode-bin") + 1]
        self.assertTrue(binary)
        self.assertNotEqual(binary, "")

    def test_agy_auth_error_field_is_blocked_not_failed(self):
        stdout = json.dumps({
            "status": "ERROR",
            "response": "",
            "error": "authentication failed or timed out",
            "finished_reason": "error",
        })
        envelope = AgyAdapter().parse_output(stdout)
        self.assertEqual(envelope.status, "BLOCKED")
        self.assertEqual(envelope.reason, "authentication_required")
        self.assertIn("authentication", envelope.final_message)

    def test_agy_interactive_auth_prompt_is_blocked(self):
        envelope = AgyAdapter().parse_output(json.dumps({"status": "ERROR", "error": "Authentication required. Please visit the URL to log in:"}))
        self.assertEqual(envelope.status, "BLOCKED")
        self.assertEqual(envelope.reason, "authentication_required")

    def test_all_adapters_do_not_hardcode_model_by_default(self):
        for adapter in [ClaudeAdapter(), CodexAdapter(), AgyAdapter(), OpenCodeAdapter()]:
            argv = adapter.build_argv(self.workspace, self.config, "Document")
            self.assertNotIn("--model", argv)

    def test_explicit_override_is_passed_only_when_configured(self):
        self.config.model_policy = "override"
        self.config.model_override = "provider/model"
        for adapter in [ClaudeAdapter(), CodexAdapter(), AgyAdapter(), OpenCodeAdapter()]:
            argv = adapter.build_argv(self.workspace, self.config, "Document")
            self.assertIn("--model", argv)
            self.assertIn("provider/model", argv)

    def test_environment_denylist_removes_values_without_printing_them(self):
        original_path = os.environ.get("PATH")
        os.environ["GITHUB_TOKEN"] = "test-secret-value"
        os.environ["PATH"] = "/usr/bin:/bin"
        try:
            env = CodexAdapter().build_env(self.workspace, self.config)
            self.assertNotIn("GITHUB_TOKEN", env)
            self.assertIn("PATH", env)
        finally:
            os.environ.pop("GITHUB_TOKEN", None)
            if original_path is None:
                os.environ.pop("PATH", None)
            else:
                os.environ["PATH"] = original_path

    def test_parse_and_classify_claude_error_max_turns(self):
        envelope = ClaudeAdapter().parse_output(json.dumps({"is_error": True, "subtype": "error_max_turns", "result": ""}))
        self.assertEqual(envelope.status, "FAILED")
        self.assertEqual(envelope.reason, "error_max_turns")

    def test_parse_codex_jsonl_uses_final_agent_message(self):
        stdout = "\n".join([
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "first"}}),
            json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "final"}}),
            json.dumps({"type": "turn.completed", "usage": {}}),
        ])
        envelope = CodexAdapter().parse_output(stdout)
        self.assertEqual(envelope.final_message, "final")
        self.assertEqual(envelope.status, "SUCCESS")

    def test_agy_waiting_and_auth_are_blocked(self):
        waiting = AgyAdapter().parse_output(json.dumps({"status": "WAITING", "response": "review"}))
        auth = AgyAdapter().parse_output(json.dumps({"status": "ERROR", "response": "authentication required"}))
        self.assertEqual(waiting.status, "BLOCKED")
        self.assertEqual(auth.status, "BLOCKED")

    def test_agy_denied_tool_with_success_is_recovered(self):
        envelope = AgyAdapter().parse_output(json.dumps({
            "status": "SUCCESS",
            "response": "",
            "denied_actions": [{"action": "command", "display_name": "Bash"}],
        }))
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertIn("permission_denied_recovered", envelope.reason)

    def test_agy_denied_tool_without_success_is_blocked(self):
        envelope = AgyAdapter().parse_output(json.dumps({
            "status": "ERROR",
            "response": "",
            "denied_actions": [{"action": "command", "display_name": "Bash"}],
        }))
        self.assertEqual(envelope.status, "BLOCKED")
        self.assertEqual(envelope.reason, "permission_denied")

    def test_opencode_json_events_ignore_intermediate_text(self):
        stdout = "\n".join([
            json.dumps({"type": "text", "part": {"text": "working"}}),
            json.dumps({"type": "text", "part": {"text": "done"}}),
            json.dumps({"type": "step_finish", "part": {"reason": "stop"}}),
        ])
        envelope = OpenCodeAdapter().parse_output(stdout)
        self.assertEqual(envelope.final_message, "done")


if __name__ == "__main__":
    unittest.main()


class OpenCodeDenialRecoveryTests(unittest.TestCase):
    def test_denied_tool_with_completed_output_is_eligible(self):
        stdout = "\n".join([
            json.dumps({"type": "tool_use", "part": {"state": {"status": "error", "error": "Permission denied: shell"}}}),
            json.dumps({"type": "text", "part": {"text": "completed"}}),
        ])
        envelope = OpenCodeAdapter().parse_output(stdout)
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertIn("permission_denied_recovered", envelope.reason)

    def test_denial_without_any_output_is_blocked(self):
        stdout = json.dumps({"type": "tool_use", "part": {"state": {"status": "error", "error": "Permission denied: shell"}}})
        envelope = OpenCodeAdapter().parse_output(stdout)
        self.assertEqual(envelope.status, "BLOCKED")
