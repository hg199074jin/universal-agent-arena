import json
import tempfile
import unittest
from pathlib import Path

from arena.adapters.base import TASK_PROMPT
from arena.adapters.pi import PiAdapter
from arena.adapters.stepcode import StepCodeAdapter
from arena.config import AgentConfig, default_config
from arena.runner import ADAPTERS


class RouteAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.workspace = Path(self.tmp.name)
        self.config = default_config()

    def tearDown(self):
        self.tmp.cleanup()

    def test_registry_exposes_pi_and_stepcode_only_for_new_routes(self):
        self.assertIs(ADAPTERS["pi"], PiAdapter)
        self.assertIs(ADAPTERS["stepcode"], StepCodeAdapter)
        self.assertNotIn("zcode", ADAPTERS)

    def test_stepcode_uses_configured_node_entry_and_medium_not_max(self):
        self.config.agents = {
            "stepcode": AgentConfig(
                command="node",
                cli_entry="/opt/stepcode/step.js",
                model="magpie/stepfun/step-5",
                effort="medium",
            )
        }
        argv = StepCodeAdapter().build_argv(self.workspace, self.config, "Document")
        self.assertEqual(Path(argv[0]).stem.lower(), "node")
        self.assertEqual(argv[1], "/opt/stepcode/step.js")
        self.assertIn("--print", argv)
        self.assertIn("json", argv)
        self.assertEqual(argv[argv.index("--provider") + 1], "magpie")
        self.assertEqual(argv[argv.index("--model") + 1], "stepfun/step-5")
        self.assertEqual(argv[argv.index("--thinking") + 1], "medium")
        self.assertNotIn("max", argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "read,bash,edit,write")
        self.assertEqual(argv[argv.index("--approval-mode") + 1], "auto")
        self.assertEqual(argv[-1], TASK_PROMPT)

    def test_pi_argv_uses_configured_node_entry_agent_dir_and_low(self):
        self.config.agents = {
            "pi": AgentConfig(
                command="node",
                cli_entry="/opt/pi/cli.js",
                agent_dir="/tmp/pi-agent",
                model="magpie/zhipu/glm-5.4",
                effort="low",
            )
        }
        argv = PiAdapter().build_argv(self.workspace, self.config, "Document")
        self.assertEqual(Path(argv[0]).stem.lower(), "node")
        self.assertEqual(argv[1], "/opt/pi/cli.js")
        self.assertEqual(argv[argv.index("--agent-dir") + 1], "/tmp/pi-agent")
        self.assertIn("--mode", argv)
        self.assertEqual(argv[argv.index("--mode") + 1], "json")
        self.assertEqual(argv[argv.index("--provider") + 1], "magpie")
        self.assertEqual(argv[argv.index("--model") + 1], "zhipu/glm-5.4")
        self.assertEqual(argv[argv.index("--thinking") + 1], "low")
        self.assertNotIn("max", argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "read,bash,edit,write")
        self.assertEqual(argv[-1], TASK_PROMPT)

    def test_pi_parse_authoritative_message_end_ignores_deltas(self):
        stdout = "\n".join([
            json.dumps({"type": "session", "version": 3, "id": "x"}),
            json.dumps({"type": "message_update", "usage": {"input": 1}, "assistantMessageEvent": {"type": "text_delta", "delta": "OK"}}),
            json.dumps({"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "done"}], "stopReason": "stop", "usage": {"input": 474, "output": 3}, "model": "zhipu/glm-5.4", "provider": "magpie", "thinkingLevel": "low"}}),
            json.dumps({"type": "agent_settled", "aborted": False}),
        ])
        envelope = PiAdapter().parse_output(stdout)
        self.assertEqual(envelope.status, "SUCCESS")
        self.assertEqual(envelope.final_message, "done")
        self.assertEqual(envelope.usage["input"], 474)
        self.assertEqual(envelope.model, "zhipu/glm-5.4")
        self.assertEqual(envelope.provider, "magpie")
        self.assertEqual(envelope.effort, "low")

    def test_pi_parse_final_assistant_and_failed_retry(self):
        ok = json.dumps({"type": "message_end", "message": {"role": "assistant", "content": [{"type": "text", "text": "final"}], "stopReason": "stop"}})
        self.assertEqual(PiAdapter().parse_output(ok).final_message, "final")
        failed = json.dumps({"type": "auto_retry_end", "success": False, "finalError": "authentication failed"})
        self.assertEqual(PiAdapter().parse_output(failed).status, "BLOCKED")
        self.assertEqual(PiAdapter().parse_output("").status, "FAILED")


if __name__ == "__main__":
    unittest.main()
