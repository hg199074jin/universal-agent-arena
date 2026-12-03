import unittest
from unittest.mock import patch

from arena import process


class WindowsTerminationTests(unittest.TestCase):
    def test_graceful_taskkill_then_force_when_process_survives(self):
        calls = []
        alive = {"value": True}

        def fake_taskkill(pid, force):
            calls.append((pid, force))
            if force:
                alive["value"] = False
            return True

        def fake_exists(pid):
            return alive["value"]

        with patch.object(process, "_windows_taskkill", side_effect=fake_taskkill), patch.object(
            process, "_windows_process_exists", side_effect=fake_exists
        ), patch.object(process.time, "sleep", return_value=None):
            result = process._windows_terminate_tree(1234, grace_seconds=1.0)

        self.assertTrue(result)
        self.assertEqual(calls[0], (1234, False))
        self.assertEqual(calls[-1], (1234, True))
        self.assertTrue(all(pid == 1234 for pid, _ in calls))

    def test_already_exited_process_short_circuits(self):
        calls = []
        with patch.object(process, "_windows_process_exists", return_value=False), patch.object(
            process, "_windows_taskkill", side_effect=lambda pid, force: calls.append(force) or True
        ):
            self.assertTrue(process._windows_terminate_tree(42))
        self.assertEqual(calls, [])
