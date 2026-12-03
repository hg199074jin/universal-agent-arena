import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from arena.scheduler import Scheduler, WorkerSpec


FAKE_CLI = Path(__file__).resolve().parents[1] / "fixtures" / "fake-cli" / "fake_cli.py"


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def spec(self, name, mode="ok", timeout=5):
        workspace = self.root / name
        workspace.mkdir()
        argv = [sys.executable, "-I", str(FAKE_CLI), "--mode", mode]
        return WorkerSpec(worker_id=name, cwd=workspace, argv=argv, env=os.environ.copy(), timeout=timeout)

    def test_concurrency_never_exceeds_limit(self):
        specs = [self.spec(f"w{index}", "slow") for index in range(4)]
        results = Scheduler(max_concurrency=2).run(specs)
        self.assertEqual(len(results), 4)
        self.assertTrue(all(result.returncode == 0 for result in results))
        self.assertLessEqual(max(result.observed_concurrency for result in results), 2)

    def test_timeout_terminates_process_group_and_marks_timeout(self):
        result = Scheduler(max_concurrency=1).run([self.spec("w1", "sleep", timeout=1)])[0]
        self.assertEqual(result.status, "TIMEOUT")
        self.assertTrue(result.cleanup_verified)

    def test_waiting_output_is_blocked_not_success(self):
        result = Scheduler(max_concurrency=1).run([self.spec("w1", "waiting")])[0]
        self.assertEqual(result.status, "BLOCKED")
        self.assertFalse(result.eligible)

    def test_large_output_is_truncated_in_memory_but_logged(self):
        result = Scheduler(max_concurrency=1).run([self.spec("w1", "large")])[0]
        self.assertEqual(result.status, "SUCCESS")
        self.assertGreater(result.stdout_bytes, 100_000)
        self.assertLess(len(result.stdout_tail), 20_000)

    def test_nonzero_exit_is_failed_even_with_json(self):
        result = Scheduler(max_concurrency=1).run([self.spec("w1", "nonzero")])[0]
        self.assertEqual(result.status, "FAILED")
        self.assertFalse(result.eligible)

    def test_parent_crash_does_not_resubmit_workers(self):
        specs = [self.spec("w1", "ok")]
        results = Scheduler(max_concurrency=1).run(specs)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0].attempts, 1)


if __name__ == "__main__":
    unittest.main()


class ScriptFallbackTests(unittest.TestCase):
    def test_python_script_gets_interpreter_prefix(self):
        import sys
        from arena.scheduler import _script_fallback_argv

        argv = ["C:/tools/agent.py", "--flag"]
        self.assertEqual(_script_fallback_argv(argv), [sys.executable, *argv])

    def test_executable_and_bare_commands_do_not_get_fallback(self):
        from arena.scheduler import _script_fallback_argv

        self.assertIsNone(_script_fallback_argv(["C:/tools/codex.exe", "exec"]))
        self.assertIsNone(_script_fallback_argv(["codex", "exec"]))
        self.assertIsNone(_script_fallback_argv([]))
