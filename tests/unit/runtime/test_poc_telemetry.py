"""P03 PoC: telemetry track is non-authoritative; summaries enter the main chain."""
import tempfile
import time
import unittest
from pathlib import Path

from arena.runtime import telemetry
from arena.runtime.events import replay
from arena.storage import catalog


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run_dir = self.root / "runs" / "run-1"
        self.run_dir.mkdir(parents=True)
        self.stream = self.run_dir / "events.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_high_frequency_writes_do_not_enter_main_chain(self):
        store = telemetry.TelemetryStore(self.run_dir)
        started = time.monotonic()
        for index in range(10_000):
            store.record(slot="A", kind="TOOL_CALLED", summary=f"step {index}")
        store.close()
        elapsed = time.monotonic() - started
        lines = self.run_dir.joinpath("telemetry.jsonl").read_text().splitlines()
        self.assertEqual(len(lines), 10_000)
        # No hash chain, no durable seq in telemetry.
        self.assertNotIn('"sha256"', lines[0])
        self.assertNotIn('"seq"', lines[0])
        # The authoritative stream is untouched by telemetry writes.
        self.assertFalse(self.stream.exists())

    def test_loss_of_telemetry_never_authorizes_anything(self):
        store = telemetry.TelemetryStore(self.run_dir)
        for index in range(100):
            store.record(slot="A", kind="TOOL_CALLED", summary=f"step {index}")
        store.close()
        telemetry_path = self.run_dir / "telemetry.jsonl"
        self.assertTrue(telemetry_path.exists())
        # Crash: telemetry vanishes entirely.
        telemetry_path.unlink()
        # Discovery and business truth never consult telemetry.
        from arena.runtime.events import append

        append(
            self.stream, "RUN_CREATED", {"task_hash": "f" * 64},
            idempotency_key="create-run-1", stream_id="run-1", run_id="run-1",
        )
        catalog.register_run(
            self.root,
            "run-1",
            create_key="k1",
            initial_event_hash=replay(self.stream)[0].event["sha256"],
            controlled_path="runs/run-1",
        )
        self.assertEqual(catalog.discover_runs(self.root), ["run-1"])

    def test_telemetry_retention_is_bounded(self):
        store = telemetry.TelemetryStore(self.run_dir, max_bytes=4096)
        accepted = 0
        for index in range(1000):
            if store.record(slot="A", kind="TOOL_CALLED", summary="x" * 100):
                accepted += 1
        store.close()
        size = (self.run_dir / "telemetry.jsonl").stat().st_size
        self.assertLessEqual(size, 4096 + 200)  # marker may exceed by one line
        self.assertGreater(store.dropped, 0)
        lines = store.read_all()
        self.assertEqual(lines[-1]["kind"], "TELEMETRY_TRUNCATED")
        self.assertLess(accepted, 1000)

    def test_summary_is_a_business_event_in_main_chain(self):
        store = telemetry.TelemetryStore(self.run_dir)
        for index in range(5):
            store.record(slot="A", kind="TOOL_CALLED", summary=f"step {index}")
        store.close()
        telemetry.record_summary(
            self.stream,
            run_id="run-1",
            slot="A",
            attempts=1,
            duration_seconds=1.5,
        )
        records = replay(self.stream)
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].event["kind"], "TELEMETRY_SUMMARY")
        self.assertEqual(records[0].payload["attempts"], 1)
        # No telemetry detail (identity/paths) rides the public summary.
        self.assertEqual(records[0].event["visibility"], "public")


if __name__ == "__main__":
    unittest.main()
