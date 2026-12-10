"""S12/S23: decision and delivery version allocation is cross-process atomic.

The Web mutation lock is per-instance and the CLI takes no in-process lock. Two
independent processes must not both read version N and write N+1. These tests
hold the read window open in each child so the race is reproducible: without
the companion stream lock, all children append the same version.

Spawn is used so the scenario is also valid on Windows; the child patches its
own read function only.
"""
from __future__ import annotations

import json
import multiprocessing
import tempfile
import time
import unittest
from pathlib import Path


def _decision_child(run_dir: str, barrier, queue) -> None:
    from arena.delivery.version import DecisionError, RunContext, create_decision

    original = RunContext.load_decisions

    def slow_load(self):
        items = original(self)
        # Hold the read window open: a correct implementation serializes the
        # read + append under one cross-process lock; a broken one lets every
        # child see version 0 and append version 1.
        time.sleep(0.2)
        return items

    RunContext.load_decisions = slow_load
    barrier.wait()
    try:
        decision = create_decision(
            RunContext(Path(run_dir)),
            claim_id="C1", decision_type="accept", reason="concurrent review",
            base_version=0,
        )
        queue.put(("ok", decision["version"]))
    except DecisionError as exc:
        queue.put(("error", str(exc)))
    except Exception as exc:  # noqa: BLE001 - report the real failure to the parent
        queue.put(("unexpected", type(exc).__name__, str(exc)))


def _delivery_child(run_dir: str, barrier, queue) -> None:
    from arena.delivery.version import DeliveryError, RunContext, create_delivery_version

    original = Path.read_text

    def slow_read(self, *args, **kwargs):
        text = original(self, *args, **kwargs)
        if self.name == ".versions":
            # Same reproducible window as the decision test.
            time.sleep(0.2)
        return text

    Path.read_text = slow_read
    barrier.wait()
    try:
        record = create_delivery_version(RunContext(Path(run_dir)), delivery_id="d")
        queue.put(("ok", record["version"]))
    except DeliveryError as exc:
        queue.put(("error", str(exc)))
    except Exception as exc:  # noqa: BLE001
        queue.put(("unexpected", type(exc).__name__, str(exc)))


class CrossProcessVersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run_dir = self.root / "runs" / "run-concurrent"
        self.run_dir.mkdir(parents=True)
        self.context = multiprocessing.get_context("spawn")

    def tearDown(self):
        self.tmp.cleanup()

    def _run_children(self, target, count=4) -> list[tuple]:
        barrier = self.context.Barrier(count)
        queue = self.context.Queue()
        processes = [
            self.context.Process(target=target, args=(str(self.run_dir), barrier, queue))
            for _ in range(count)
        ]
        for process in processes:
            process.start()
        results = [queue.get(timeout=60) for _ in range(count)]
        for process in processes:
            process.join(timeout=60)
            self.assertEqual(process.exitcode, 0, f"child failed: {process.exitcode}")
        return results

    def test_decisions_from_independent_processes_have_distinct_versions(self):
        results = self._run_children(_decision_child)
        ok = [item for item in results if item[0] == "ok"]
        errors = [item for item in results if item[0] == "error"]
        self.assertEqual(len(ok), 1, results)
        self.assertEqual(ok[0][1], 1)
        self.assertEqual(len(errors), 3, results)
        for item in errors:
            self.assertTrue(
                "BASE_SUPERSEDED" in item[1] or "VERSION_CONFLICT" in item[1], item
            )
        lines = [
            json.loads(line)
            for line in (self.run_dir / "decisions.jsonl").read_text().splitlines()
            if line.strip()
        ]
        self.assertEqual([line["version"] for line in lines], [1])

    def test_delivery_versions_from_independent_processes_are_unique(self):
        results = self._run_children(_delivery_child)
        self.assertTrue(all(item[0] == "ok" for item in results), results)
        versions = sorted(item[1] for item in results)
        self.assertEqual(versions, [1, 2, 3, 4])
        versions_doc = json.loads((self.run_dir / "deliveries" / ".versions").read_text())
        self.assertEqual(sorted(item["version"] for item in versions_doc), [1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
