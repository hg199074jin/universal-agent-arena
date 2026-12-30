"""F05: performance checks — event append/replay, index rebuild, metrics aggregation.

Real measurements, generous regression ceilings (not micro-benchmarks): this
test guards against order-of-magnitude regressions and records the measured
numbers in the evidence index (F05). Each measurement prints a PERF line.
"""
import tempfile
import time
import unittest
from pathlib import Path

from arena.benchmark import aggregation
from arena.runtime.events import append, replay
from arena.storage import catalog, projection


class PerformanceChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_event_append_and_replay_throughput(self):
        stream = self.root / "events.jsonl"
        n = 500
        started = time.monotonic()
        for i in range(n):
            append(stream, "PUBLIC_STATE_CHANGED", {"i": i},
                   idempotency_key=f"perf-{i}", run_id="perf-run", visibility="public")
        append_elapsed = time.monotonic() - started
        started = time.monotonic()
        records = replay(stream)
        replay_elapsed = time.monotonic() - started
        self.assertEqual(len(records), n)
        print(f"PERF append {n}: {append_elapsed:.3f}s ({n / append_elapsed:.0f}/s)")
        print(f"PERF replay {n}: {replay_elapsed:.3f}s")
        self.assertLess(append_elapsed, 30.0, "event append regressed beyond 30s/500")
        self.assertLess(replay_elapsed, 5.0, "event replay regressed beyond 5s/500")

    def test_index_rebuild_time(self):
        runs = 30
        for i in range(runs):
            run_id = f"run-{i:03d}"
            stream = self.root / "runs" / run_id / "events.jsonl"
            stream.parent.mkdir(parents=True)
            append(stream, "RUN_CREATED", {"task_hash": "e" * 64},
                   idempotency_key=f"create-{run_id}", stream_id=run_id, run_id=run_id)
            append(stream, "RUN_STATE_CHANGED", {"from": "CREATED", "to": "RUNNING"},
                   idempotency_key=f"state-{run_id}", stream_id=run_id, run_id=run_id)
            initial_hash = replay(stream)[0].event["sha256"]
            catalog.register_run(self.root, run_id, create_key=f"key-{run_id}",
                                 initial_event_hash=initial_hash,
                                 controlled_path=f"runs/{run_id}")
        db = self.root / "index.db"
        started = time.monotonic()
        projection.rebuild_index(self.root, db)
        elapsed = time.monotonic() - started
        rows = projection.indexed_runs(db)
        self.assertEqual(len(rows), runs)
        print(f"PERF index rebuild {runs} runs: {elapsed:.3f}s")
        self.assertLess(elapsed, 30.0, "index rebuild regressed beyond 30s/30 runs")

    def test_metrics_aggregation_time(self):
        # The REAL scoring path (S17: no second score model exists): 2000
        # evaluation units through the profile/leaderboard/trend core, with
        # 200 tracked runs whose facts they are joined to.
        units = [
            {
                "candidate": f"agent-{i % 4}",
                "track_ref": "", "trial": "", "run_id": f"run-{i % 200}",
                "attempt_id": None, "case_id": f"case-{i % 50}",
                "status": "ok" if i % 3 else "incomplete",
                "complete": bool(i % 3), "tp": 1 if i % 3 else 0, "fp": 0,
                "fn": 0 if i % 3 else None, "precision": 1.0, "recall": 1.0,
                "oracle_points": 1, "adjudicated_points": 1,
                "pending_points": 0 if i % 3 else 1,
                "confirmed_points": [f"p{i}"] if i % 3 else [],
                "rejected_points": [], "false_claims": [],
                "invalidated_points": [], "mappings": 1,
            }
            for i in range(2000)
        ]
        trials = {
            f"T{i}": {
                "trial_id": f"T{i}", "config_fingerprint": f"cfg{i % 4}",
                "track_version": "1.0", "case_id": f"case-{i % 50}",
                "recorded_at": "2026-12-01T00:00:00+00:00",
            }
            for i in range(50)
        }
        facts = {
            f"run-{i}": {
                "run_id": f"run-{i}", "state": "COMPLETED", "business_complete": True,
                "strategy": "race", "race_type": "Mission", "workspace_type": "Document",
                "task_family": "fam", "config_fingerprint": None, "week": "2026-W49",
                "rule_version": None, "track_version": None, "trial_id": None,
                "duration_seconds": 10.0, "cost_status": "actual", "cost_usd": 0.01,
                "workers": {f"agent-{j}": {"status": "SUCCESS", "elapsed_seconds": 5.0,
                                           "tokens": 100, "observed_model": f"m{j}",
                                           "cli_version": "1.0"}
                            for j in range(4)},
                "frozen_verdict": None, "blind_map": None,
            }
            for i in range(200)
        }
        families = {f"case-{i}": "fam" for i in range(2000)}
        started = time.monotonic()
        profiles = aggregation.build_profiles(
            units, facts_by_run=facts, trials=trials, families=families,
        )
        leaderboard = aggregation.build_leaderboard(profiles)
        trends = aggregation.build_trends(
            units, facts_by_run=facts, trials=trials, families=families,
        )
        elapsed = time.monotonic() - started
        self.assertEqual(aggregation.METRIC_DEFINITION_VERSION, "1.3")
        self.assertGreaterEqual(len(profiles), 4)
        self.assertGreaterEqual(len(leaderboard), 4)
        self.assertGreaterEqual(len(trends["buckets"]), 1)
        print(f"PERF metrics profiles/trends 2000 units: {elapsed:.3f}s")
        self.assertLess(elapsed, 2.0, "metrics aggregation regressed beyond 2s/2000 units")


if __name__ == "__main__":
    unittest.main()
