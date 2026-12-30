"""C01/C-T04: dependency-satisfied scheduling + failure propagation."""
import threading
import time
import unittest

from arena.scheduler import run_node_waves


class WaveSchedulingTests(unittest.TestCase):
    def test_dependency_order_respected(self):
        order = []
        order_lock = threading.Lock()

        def run_node(node):
            with order_lock:
                order.append(node["node_id"])
            return {"ok": True}

        results = run_node_waves(
            [
                {"node_id": "a", "dependencies": []},
                {"node_id": "b", "dependencies": ["a"]},
                {"node_id": "c", "dependencies": ["b"]},
            ],
            run_node=run_node,
        )
        self.assertTrue(results["a"]["ok"])
        self.assertTrue(results["b"]["ok"])
        self.assertTrue(results["c"]["ok"])
        self.assertEqual(order, ["a", "b", "c"])

    def test_failure_propagates_to_descendants(self):
        def run_node(node):
            if node["node_id"] == "a":
                return {"ok": False, "status": "FAILED"}
            return {"ok": True}

        results = run_node_waves(
            [
                {"node_id": "a", "dependencies": []},
                {"node_id": "b", "dependencies": ["a"]},
                {"node_id": "c", "dependencies": ["b"]},
            ],
            run_node=run_node,
        )
        self.assertFalse(results["a"]["ok"])
        self.assertEqual(results["b"]["status"], "SKIPPED_DEPENDENCY_FAILED")
        self.assertEqual(results["c"]["status"], "SKIPPED_DEPENDENCY_FAILED")

    def test_non_success_status_propagates_as_failure(self):
        # CR-014: TIMEOUT (like BLOCKED/CANCELLED/INTERRUPTED) is not SUCCESS —
        # a half-done upstream node must not unlock its descendants.
        def run_node(node):
            if node["node_id"] == "a":
                return {"ok": False, "status": "TIMEOUT"}
            return {"ok": True}

        results = run_node_waves(
            [
                {"node_id": "a", "dependencies": []},
                {"node_id": "b", "dependencies": ["a"]},
                {"node_id": "c", "dependencies": ["b"]},
            ],
            run_node=run_node,
        )
        self.assertFalse(results["a"]["ok"])
        self.assertEqual(results["b"]["status"], "SKIPPED_DEPENDENCY_FAILED")
        self.assertEqual(results["c"]["status"], "SKIPPED_DEPENDENCY_FAILED")

    def test_ready_wave_runs_concurrently(self):
        # CR-014: independent ready nodes in one wave must overlap, not run
        # sequentially. Peak observed concurrency >= 2 proves the overlap.
        lock = threading.Lock()
        state = {"active": 0, "peak": 0}

        def run_node(node):
            with lock:
                state["active"] += 1
                state["peak"] = max(state["peak"], state["active"])
            time.sleep(0.2)
            with lock:
                state["active"] -= 1
            return {"ok": True}

        results = run_node_waves(
            [
                {"node_id": "a", "dependencies": []},
                {"node_id": "b", "dependencies": []},
                {"node_id": "c", "dependencies": []},
            ],
            max_concurrency=3,
            run_node=run_node,
        )
        self.assertTrue(all(results[name]["ok"] for name in ("a", "b", "c")))
        self.assertGreaterEqual(state["peak"], 2)

    def test_wave_execution_error_fails_only_that_node(self):
        def run_node(node):
            if node["node_id"] == "b":
                raise RuntimeError("boom")
            return {"ok": True}

        results = run_node_waves(
            [
                {"node_id": "a", "dependencies": []},
                {"node_id": "b", "dependencies": []},
            ],
            max_concurrency=2,
            run_node=run_node,
        )
        self.assertTrue(results["a"]["ok"])
        self.assertFalse(results["b"]["ok"])

    def test_cycle_rejected(self):
        with self.assertRaises(ValueError):
            run_node_waves(
                [
                    {"node_id": "a", "dependencies": ["b"]},
                    {"node_id": "b", "dependencies": ["a"]},
                ],
                run_node=lambda node: {"ok": True},
            )


if __name__ == "__main__":
    unittest.main()
