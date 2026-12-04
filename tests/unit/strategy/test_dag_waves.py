"""C01/C-T04: dependency-satisfied scheduling + failure propagation."""
import unittest

from arena.scheduler import run_node_waves


class WaveSchedulingTests(unittest.TestCase):
    def test_dependency_order_respected(self):
        order = []

        def run_node(node):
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
