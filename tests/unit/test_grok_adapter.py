import json
import tempfile
import unittest
from pathlib import Path

from arena.adapters.grok import GrokAdapter
from arena.config import AgentConfig, default_config


class GrokAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.workspace = Path(self.tmp.name)
        self.config = default_config()

    def tearDown(self):
        self.tmp.cleanup()

    def test_argv_headless_is_json_with_explicit_model_and_cwd(self):
        adapter = GrokAdapter()
        self.config.agents = {"grok": AgentConfig(command=r"C:\Users\jin_z\.grok\bin\grok.exe", model="magpie/grok/grok-4.7")}
        argv = adapter.build_argv(self.workspace, self.config, "Document")
        self.assertEqual(argv[0], r"C:\Users\jin_z\.grok\bin\grok.exe")
        self.assertIn("-p", argv)
        self.assertIn("--output-format", argv)
        self.assertIn("json", argv)
        self.assertIn("--always-approve", argv)
        self.assertIn("--cwd", argv)
        self.assertIn(str(self.workspace), argv)
        model_index = argv.index("--model")
        self.assertEqual(argv[model_index + 1], "magpie/grok/grok-4.7")

    def test_argv_uses_base_default_command_when_unconfigured(self):
        argv = GrokAdapter().build_argv(self.workspace, self.config, "Document")
        self.assertIn("grok", argv[0].lower())

    def test_parse_output_json_success(self):
        adapter = GrokAdapter()
        envelope = adapter.parse_output(json.dumps({"status": "SUCCESS", "text": "done"}))
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertEqual(envelope.final_message, "done")

    def test_parse_output_tolerates_bom(self):
        adapter = GrokAdapter()
        envelope = adapter.parse_output("\ufeff" + json.dumps({"status": "SUCCESS", "text": "bom"}))
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertEqual(envelope.final_message, "bom")

    def test_parse_output_no_model_by_default(self):
        argv = GrokAdapter().build_argv(self.workspace, self.config, "Document")
        self.assertNotIn("--model", argv)

    def test_parse_auth_error_is_blocked_not_failed(self):
        adapter = GrokAdapter()
        envelope = adapter.parse_output(json.dumps({"error": "authentication required"}))
        self.assertEqual(envelope.status, "BLOCKED")
        self.assertEqual(envelope.reason, "authentication_required")

    def test_parse_denied_with_success_is_recovered(self):
        adapter = GrokAdapter()
        envelope = adapter.parse_output(json.dumps({
            "status": "SUCCESS",
            "text": "partial work",
            "denied_actions": ["bash blocked"],
        }))
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertIn("permission_denied_recovered", envelope.reason)

    def test_parse_denied_without_success_is_blocked(self):
        adapter = GrokAdapter()
        envelope = adapter.parse_output(json.dumps({
            "status": "FAILED",
            "denied_actions": ["bash blocked"],
        }))
        self.assertEqual(envelope.status, "BLOCKED")
        self.assertEqual(envelope.reason, "permission_denied")

    def test_parse_invalid_json_falls_back_to_text(self):
        adapter = GrokAdapter()
        envelope = adapter.parse_output("plain text answer")
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertEqual(envelope.final_message, "plain text answer")

    def test_parse_empty_output_is_failed(self):
        adapter = GrokAdapter()
        envelope = adapter.parse_output("")
        self.assertEqual(envelope.status, "FAILED")
        self.assertEqual(envelope.reason, "no_final_message")


if __name__ == "__main__":
    unittest.main()