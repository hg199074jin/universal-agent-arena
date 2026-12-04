"""F05: performance checks — event append/replay, index rebuild, metrics aggregation.

Real measurements, generous regression ceilings (not micro-benchmarks): this
test guards against order-of-magnitude regressions and records the measured
numbers in the evidence index (F05). Each measurement prints a PERF line.
"""
import tempfile
import time
import unittest
from pathlib import Path

from arena.benchmark.metrics import MetricsInput, MappingInput, snapshot
from arena.runtime.events import append, replay
from arena.storage import catalog, projection


class PerformanceChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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
        mappings = [
            MappingInput(candidate=f"agent-{i % 4}", point_id=f"p{i}",
                         human_status="confirmed" if i % 3 else "rejected")
            for i in range(2000)
        ]
        started = time.monotonic()
        result = snapshot(MetricsInput(cohort="track", mappings=mappings,
                                       verified_points=[f"p{i}" for i in range(2500)]))
        elapsed = time.monotonic() - started
        self.assertEqual(result["metric_definition_version"], "1.0")
        print(f"PERF metrics snapshot 2000 mappings: {elapsed:.3f}s")
        self.assertLess(elapsed, 2.0, "metrics aggregation regressed beyond 2s/2000 mappings")


if __name__ == "__main__":
    unittest.main()
