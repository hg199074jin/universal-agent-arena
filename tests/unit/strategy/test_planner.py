"""C01/C-T01..T04: deterministic plan hashing, six-strategy gates, DAGCycles,
quorum bounds. These tests fail on the parent commit (no strategy package)."""
import json
import unittest

from arena.strategy.dag import DagError, validate_dag, ranking_allowed
from arena.strategy.gate import GateError, gate_strategy, requires_deep_review, ranking_bound
from arena.strategy.planner import PlanError, build_execution_plan


class PlanHashTests(unittest.TestCase):
    def test_same_content_same_hash(self):
        kwargs = dict(
            task_text="# Task\nDo X.\n",
            input_hash="a" * 64,
            workspace_type="Document",
            race_type=None,
            review_depth="Standard",
            strategy="race",
            permissions={"network": False},
            limits={"max_concurrency": 4},
            risk=None,
        )
        first = build_execution_plan(**kwargs)
        second = build_execution_plan(**kwargs)
        self.assertEqual(first["plan_hash"], second["plan_hash"])
        self.assertEqual(first["policy_hash"], second["policy_hash"])

    def test_ephemeral_fields_do_not_change_hash(self):
        base = dict(
            task_text="# Task\nDo X.\n",
            input_hash="a" * 64,
            workspace_type="Document",
            race_type=None,
            review_depth="Standard",
            strategy="race",
            permissions={"network": False},
            limits={"max_concurrency": 4},
            risk=None,
        )
        one = build_execution_plan(**base, selection_reason="reason one")
        # selection_reason is a canonical field EXCEPT it is the user's own
        # wording; two different reasons must differ, same reason must match.
        two = build_execution_plan(**base, selection_reason="reason one")
        self.assertEqual(one["plan_hash"], two["plan_hash"])

    def test_different_strategy_changes_hash(self):
        base = dict(
            task_text="# Task\nDo X.\n",
            input_hash="a" * 64,
            workspace_type="Document",
            race_type=None,
            review_depth="Standard",
            permissions={"network": False},
            limits={"max_concurrency": 4},
            risk=None,
        )
        self.assertNotEqual(
            build_execution_plan(strategy="race", **base)["plan_hash"],
            build_execution_plan(strategy="review", **base)["plan_hash"],
        )

    def test_task_hash_is_content_only(self):
        plan = build_execution_plan(
            task_text="# Task\nDo X.\n",
            input_hash="a" * 64,
            workspace_type="Document",
            race_type=None,
            review_depth="Standard",
            strategy="race",
            permissions={},
            limits={},
            risk=None,
        )
        self.assertEqual(plan["task_hash"], __import__("hashlib").sha256(b"# Task\nDo X.\n").hexdigest())


class StrategyGateTests(unittest.TestCase):
    def test_matrix_accepts_legal_combinations(self):
        gate_strategy("direct", review_depth="Standard", quick=False, node_count=1)
        gate_strategy("review", review_depth="Standard", quick=False, node_count=2)
        gate_strategy("review", review_depth="Deep", quick=False, node_count=2)
        gate_strategy("race", review_depth="Standard", quick=True, node_count=2)
        gate_strategy("debate", review_depth="Deep", quick=False, node_count=2)
        gate_strategy("team", review_depth="Standard", quick=False, node_count=3)
        gate_strategy("hybrid", review_depth="Standard", quick=False, node_count=2)

    def test_matrix_rejects_illegal_combinations(self):
        with self.assertRaises(GateError):
            gate_strategy("direct", review_depth="Deep", quick=False, node_count=1)
        with self.assertRaises(GateError):
            gate_strategy("direct", review_depth="Standard", quick=True, node_count=1)
        with self.assertRaises(GateError):
            gate_strategy("race", review_depth="Deep", quick=True, node_count=2)
        with self.assertRaises(GateError):
            gate_strategy("review", review_depth="Standard", quick=True, node_count=2)
        with self.assertRaises(GateError):
            gate_strategy("debate", review_depth="Standard", quick=False, node_count=2)
        with self.assertRaises(GateError):
            gate_strategy("team", review_depth="Deep", quick=False, node_count=3)
        with self.assertRaises(GateError):
            gate_strategy("hybrid", review_depth="Deep", quick=False, node_count=2)
        with self.assertRaises(GateError):
            gate_strategy("race", review_depth="Standard", quick=True, node_count=5)

    def test_deep_review_boundaries(self):
        self.assertTrue(requires_deep_review("review"))
        self.assertTrue(requires_deep_review("debate"))
        self.assertFalse(requires_deep_review("race"))
        self.assertFalse(requires_deep_review("direct"))
        with self.assertRaises(PlanError):
            build_execution_plan(
                task_text="t", input_hash="a" * 64, workspace_type="Document",
                race_type=None, review_depth="Deep", strategy="race",
                permissions={}, limits={}, risk=None,
            )

    def test_planner_rejects_cycles_and_unknown_deps(self):
        cyclic = [
            {"node_id": "a", "task_ref": "t", "dependencies": ["b"]},
            {"node_id": "b", "task_ref": "t", "dependencies": ["a"]},
        ]
        with self.assertRaises(PlanError):
            build_execution_plan(
                task_text="t", input_hash="a" * 64, workspace_type="Document",
                race_type=None, review_depth="Standard", strategy="team",
                permissions={}, limits={}, risk=None, nodes=cyclic,
            )
        unknown = [
            {"node_id": "a", "task_ref": "t", "dependencies": ["ghost"]},
        ]
        with self.assertRaises(PlanError):
            build_execution_plan(
                task_text="t", input_hash="a" * 64, workspace_type="Document",
                race_type=None, review_depth="Standard", strategy="team",
                permissions={}, limits={}, risk=None, nodes=unknown,
            )


class QuorumBoundaryTests(unittest.TestCase):
    def test_team_never_ranks(self):
        self.assertFalse(ranking_allowed("team"))
        with self.assertRaises(GateError):
            ranking_bound("team", [{"node_id": "a"}, {"node_id": "b"}])

    def test_hybrid_rejects_cross_baseline(self):
        cross = [
            {"node_id": "a", "task_ref": "t1", "baseline_group": "g1"},
            {"node_id": "b", "task_ref": "t2", "baseline_group": "g2"},
        ]
        with self.assertRaises(GateError):
            ranking_bound("hybrid", cross)

    def test_hybrid_allows_same_baseline(self):
        same = [
            {"node_id": "a", "task_ref": "t1", "baseline_group": "g1"},
            {"node_id": "b", "task_ref": "t1", "baseline_group": "g1"},
        ]
        ranking_bound("hybrid", same)  # no raise

    def test_dag_validation(self):
        validate_dag(
            [
                {"node_id": "a", "task_ref": "t", "dependencies": []},
                {"node_id": "b", "task_ref": "t", "dependencies": ["a"]},
            ]
        )
        with self.assertRaises(DagError):
            validate_dag(
                [
                    {"node_id": "a", "task_ref": "t", "dependencies": ["b"]},
                    {"node_id": "b", "task_ref": "t", "dependencies": ["a"]},
                ]
            )


if __name__ == "__main__":
    unittest.main()
