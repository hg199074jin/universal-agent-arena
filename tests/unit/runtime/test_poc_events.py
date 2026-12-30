"""P01 PoC: authoritative event stream — locks, hash chain, read boundary, recovery.

Run: PYTHONPATH=scripts python3 -m unittest tests.unit.runtime.test_poc_events -v
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from arena.runtime import events, locks
from arena.runtime.events import (
    CorruptStream,
    EventStreamError,
    IdempotencyConflict,
    append,
    expected_version,
    recover,
    replay,
)


ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "tests" / "fixtures" / "poc" / "helper_append.py"
HOLD_HELPER = ROOT / "tests" / "fixtures" / "poc" / "helper_hold_lock.py"


def _forge(record: dict, **changes) -> str:
    """Rebuild a self-consistent line with mutations (hash recomputed) for negative tests."""
    event = dict(record)
    event.update(changes)
    event["sha256"] = events._line_sha256(
        events.canonical({k: v for k, v in event.items() if k != "sha256"})
    )
    return events.canonical(event)


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.stream = Path(self.tmp.name) / "run.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_chain_seq_hash_prev_and_envelope_fields(self):
        first = append(self.stream, "RUN_CREATED", {"task_hash": "a" * 64}, idempotency_key="k1")
        second = append(self.stream, "INPUT_FROZEN", {"input_manifest_ref": "x"}, idempotency_key="k2")
        self.assertEqual(first.seq, 1)
        self.assertIsNone(first.event["prev_hash"])
        self.assertEqual(second.seq, 2)
        self.assertEqual(second.event["prev_hash"], first.event["sha256"])
        for field in ("public_slot", "attempt_id", "run_id", "idempotency_key"):
            self.assertIn(field, first.event)
        self.assertIsNone(first.event["public_slot"])
        self.assertIsNone(first.event["attempt_id"])
        self.assertIn("occurred_at", first.event)
        records = replay(self.stream)
        self.assertEqual([r.seq for r in records], [1, 2])
        for record in records:
            calc = events._line_sha256(
                events.canonical({k: v for k, v in record.event.items() if k != "sha256"})
            )
            self.assertEqual(record.event["sha256"], calc)

    def test_golden_canonical_hash_fixture(self):
        payload = {"b": 2, "a": "中文", "nested": {"z": None, "y": [1, 2.5]}}
        canonical = events.canonical(payload)
        self.assertEqual(
            canonical,
            '{"a":"中文","b":2,"nested":{"y":[1,2.5],"z":null}}',
        )
        self.assertEqual(
            events._line_sha256(canonical),
            "471a9a79932a01a4d8441560491450d24d360608c0ea64115055760c136ce30c",
        )

    def test_unicode_line_separators_roundtrip(self):
        payload = {"summary": "a\u2028b\u2029c\x85d"}
        append(self.stream, "RUN_CREATED", payload, idempotency_key="k-uni")
        records = replay(self.stream)
        self.assertEqual(records[0].payload["summary"], "a\u2028b\u2029c\x85d")

    def test_idempotency_same_key_same_mutation(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        again = append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        self.assertEqual(again.seq, 1)
        self.assertEqual(len(replay(self.stream)), 1)

    def test_idempotency_conflict_on_payload_change(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        with self.assertRaises(IdempotencyConflict):
            append(self.stream, "RUN_CREATED", {"n": 2}, idempotency_key="k1")

    def test_idempotency_conflict_on_mutation_identity_change(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1", run_id="run-1")
        with self.assertRaises(IdempotencyConflict):
            append(self.stream, "RUN_STATE_CHANGED", {"n": 1}, idempotency_key="k1", run_id="run-1")
        with self.assertRaises(IdempotencyConflict):
            append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1", run_id="run-2")

    def test_required_idempotency_key_enforced(self):
        with self.assertRaises(EventStreamError):
            append(self.stream, "RUN_CREATED", {"n": 1})

    def test_corrupt_middle_line_fails_closed(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        append(self.stream, "INPUT_FROZEN", {"n": 2}, idempotency_key="k2")
        lines = self.stream.read_text().splitlines()
        event = json.loads(lines[1])
        event["payload"]["n"] = 999  # tampered without rehashing
        self.stream.write_text("\n".join([lines[0], events.canonical(event)]) + "\n")
        with self.assertRaises(CorruptStream):
            replay(self.stream)
        with self.assertRaises(CorruptStream):
            append(self.stream, "TEST_EVENT", {"n": 3})

    def test_torn_tail_recovery_path(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        with self.stream.open("ab") as handle:
            handle.write(b'{"seq":2,"kind":"torn"')  # no LF
        result = recover(self.stream)
        self.assertTrue(result["recovered"])
        records = replay(self.stream)
        self.assertEqual([r.event["kind"] for r in records], ["RUN_CREATED", "RECOVERY_RECORDED"])
        self.assertEqual(records[1].payload["reason"], "torn_tail")
        backup = self.stream.parent / records[1].payload["backup_name"]
        self.assertTrue(backup.exists())
        self.assertIn(b'{"seq":2,"kind":"torn"', backup.read_bytes())

    def test_append_recovers_torn_tail_before_writing(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        with self.stream.open("ab") as handle:
            handle.write(b'{"seq":2,"partial"')
        record = append(self.stream, "INPUT_FROZEN", {"n": 2}, idempotency_key="k2")
        records = replay(self.stream)
        self.assertEqual(
            [r.event["kind"] for r in records],
            ["RUN_CREATED", "RECOVERY_RECORDED", "INPUT_FROZEN"],
        )
        self.assertEqual(record.seq, 3)
        self.assertEqual(records[1].payload["tail_bytes"], len(b'{"seq":2,"partial"'))

    def test_truncate_is_in_place_and_preserves_committed_bytes(self):
        # CR-006: recovery must truncate IN PLACE (same inode, committed prefix
        # byte-identical) — open("wb") destroyed the stream before rewriting it.
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        committed = self.stream.read_bytes()
        inode_before = self.stream.stat().st_ino
        with self.stream.open("ab") as handle:
            handle.write(b'{"torn":')
        events._truncate_to(self.stream, committed)
        self.assertEqual(self.stream.stat().st_ino, inode_before)
        self.assertEqual(self.stream.read_bytes(), committed)
        self.assertEqual([r.event["kind"] for r in replay(self.stream)], ["RUN_CREATED"])

    def test_truncate_to_empty_keeps_the_same_inode(self):
        # A torn tail with NO committed lines truncates to zero bytes in place.
        self.stream.write_bytes(b'{"torn":')
        inode_before = self.stream.stat().st_ino
        events._truncate_to(self.stream, b"")
        self.assertEqual(self.stream.stat().st_ino, inode_before)
        self.assertEqual(self.stream.read_bytes(), b"")
        self.assertEqual(replay(self.stream), [])

    def test_recover_never_rewrites_the_committed_prefix(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        committed = self.stream.read_bytes()
        with self.stream.open("ab") as handle:
            handle.write(b'{"seq":2,"partial"')
        recover(self.stream)
        data = self.stream.read_bytes()
        self.assertTrue(data.startswith(committed))
        self.assertEqual([r.event["kind"] for r in replay(self.stream)], ["RUN_CREATED", "RECOVERY_RECORDED"])

    def test_concurrent_recovery_and_replay_stay_consistent(self):
        # CR-006: replay's bounded read happens under the SAME companion lock
        # as recovery, so a concurrent truncate can never be observed
        # mid-flight (the old unlocked read could catch a half-written stream).
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        errors: list = []
        stop = threading.Event()

        def torn_tail_writer():
            while not stop.is_set():
                try:
                    with self.stream.open("ab") as handle:
                        handle.write(b'{"torn":')
                    recover(self.stream)
                except Exception as exc:  # noqa: BLE001 - collected below
                    errors.append(("recover", repr(exc)))
                time.sleep(0.001)

        def reader():
            while not stop.is_set():
                try:
                    records = replay(self.stream)
                    kinds = [r.event["kind"] for r in records]
                    if kinds and kinds[0] != "RUN_CREATED":
                        errors.append(("order", kinds[:2]))
                    for record in records:
                        calc = events._line_sha256(
                            events.canonical({k: v for k, v in record.event.items() if k != "sha256"})
                        )
                        if record.event["sha256"] != calc:
                            errors.append(("hash", record.seq))
                except CorruptStream as exc:
                    errors.append(("replay", str(exc)))
                time.sleep(0.001)

        threads = [threading.Thread(target=torn_tail_writer), threading.Thread(target=reader)]
        for thread in threads:
            thread.start()
        time.sleep(0.5)
        stop.set()
        for thread in threads:
            thread.join(timeout=5)
        self.assertEqual(errors, [])

    def test_duplicate_json_keys_rejected(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        line = self.stream.read_text().rstrip("\n")
        tampered = line[:-1] + ',"kind":"RUN_CREATED"}'
        self.stream.write_text(tampered + "\n")
        with self.assertRaises(CorruptStream):
            replay(self.stream)

    def test_unknown_schema_version_and_boolean_rejected(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        original = json.loads(self.stream.read_text().splitlines()[0])
        for bad in (2, True, "1"):
            self.stream.write_text(_forge(original, schema_version=bad) + "\n")
            with self.assertRaises(CorruptStream):
                replay(self.stream)

    def test_missing_nullable_field_rejected(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        original = json.loads(self.stream.read_text().splitlines()[0])
        for field in ("run_id", "public_slot", "attempt_id", "idempotency_key", "prev_hash"):
            event = dict(original)
            del event[field]
            event["sha256"] = events._line_sha256(
                events.canonical({k: v for k, v in event.items() if k != "sha256"})
            )
            self.stream.write_text(events.canonical(event) + "\n")
            with self.assertRaises(CorruptStream):
                replay(self.stream)

    def test_invalid_or_missing_occurred_at_rejected(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        original = json.loads(self.stream.read_text().splitlines()[0])
        for bad in ("not-a-time", "2026-12-03T08:00:00", "2026-12-03T08:00:00+08:00", 123):
            self.stream.write_text(_forge(original, occurred_at=bad) + "\n")
            with self.assertRaises(CorruptStream):
                replay(self.stream)
        event = dict(original)
        del event["occurred_at"]
        event["sha256"] = events._line_sha256(
            events.canonical({k: v for k, v in event.items() if k != "sha256"})
        )
        self.stream.write_text(events.canonical(event) + "\n")
        with self.assertRaises(CorruptStream):
            replay(self.stream)

    def test_duplicate_event_id_rejected(self):
        first = append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        append(self.stream, "TEST_EVENT", {"n": 2})
        second = json.loads(self.stream.read_text().splitlines()[1])
        forged = _forge(second, event_id=first.event_id)
        self.stream.write_text(
            self.stream.read_text().splitlines()[0] + "\n" + forged + "\n"
        )
        with self.assertRaises(CorruptStream):
            replay(self.stream)

    def test_expected_version_tracks_last_seq(self):
        self.assertEqual(expected_version(self.stream), 0)
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        append(self.stream, "INPUT_FROZEN", {"n": 2}, idempotency_key="k2")
        self.assertEqual(expected_version(self.stream), 2)


class LockSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.stream = Path(self.tmp.name) / "run.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_reader_boundary_blocks_while_writer_holds_lock(self):
        held = threading.Event()
        release = threading.Event()
        boundary_done = threading.Event()

        def writer():
            with locks.StreamWriteLock(self.stream, timeout=5):
                held.set()
                release.wait(timeout=5)

        def reader():
            held.wait(timeout=5)
            started = time.monotonic()
            with locks.ReadBoundary(self.stream, timeout=5) as boundary:
                self.assertEqual(boundary.committed_bytes, 0)
            self.assertGreaterEqual(time.monotonic() - started, 0.05)
            boundary_done.set()

        writer_thread = threading.Thread(target=writer)
        reader_thread = threading.Thread(target=reader)
        writer_thread.start()
        reader_thread.start()
        release.wait(timeout=0.1)
        time.sleep(0.1)
        self.assertFalse(boundary_done.is_set())
        release.set()
        writer_thread.join(timeout=5)
        reader_thread.join(timeout=5)
        self.assertTrue(boundary_done.is_set())

    def test_live_writer_is_never_robbed(self):
        with locks.StreamWriteLock(self.stream, timeout=5):
            with self.assertRaises(locks.LockTimeout):
                with locks.StreamWriteLock(self.stream, timeout=0.2):
                    pass

    def test_lock_file_persists_after_release(self):
        with locks.StreamWriteLock(self.stream, timeout=5):
            lock_path = Path(str(self.stream) + ".lock")
            self.assertTrue(lock_path.exists())
        self.assertTrue(lock_path.exists())  # persistent by design; OS lock released
        with locks.StreamWriteLock(self.stream, timeout=1):
            pass

    def test_lock_creates_a_private_parent_directory(self):
        nested = Path(self.tmp.name) / "deliveries" / ".versions"
        with locks.StreamWriteLock(nested, timeout=5):
            pass
        if os.name == "nt":
            # Windows has no group/world bits: directory access is ACL-based.
            self.skipTest("POSIX mode bits are not enforced on Windows")
        mode = nested.parent.stat().st_mode
        self.assertEqual(mode & 0o077, 0, f"parent mode {oct(mode)} is group/world accessible")

    def test_forced_process_death_releases_lock(self):
        env = dict(os.environ, PYTHONPATH=str(ROOT / "scripts"))
        holder = subprocess.Popen(
            [sys.executable, str(HOLD_HELPER), str(self.stream)],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(holder.stdout.readline().strip(), "locked")
            with self.assertRaises(locks.LockTimeout):
                with locks.StreamWriteLock(self.stream, timeout=0.3):
                    pass
        finally:
            holder.kill()  # SIGKILL: OS must release the flock
            holder.wait(timeout=5)
            if holder.stdout is not None:
                holder.stdout.close()
        with locks.StreamWriteLock(self.stream, timeout=2):
            pass


class TwoProcessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.stream = Path(self.tmp.name) / "run.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_two_real_processes_append_without_gap_or_dup(self):
        per_process = 25
        env = dict(os.environ, PYTHONPATH=str(ROOT / "scripts"))
        processes = [
            subprocess.Popen(
                [sys.executable, str(HELPER), str(self.stream), str(per_process), str(index)],
                env=env,
                stdin=subprocess.DEVNULL,
            )
            for index in range(2)
        ]
        for process in processes:
            self.assertEqual(process.wait(), 0)
        records = replay(self.stream)
        seqs = [r.seq for r in records]
        self.assertEqual(len(records), per_process * 2)
        self.assertEqual(seqs, list(range(1, per_process * 2 + 1)))
        prev_hash = None
        for record in records:
            self.assertEqual(record.event["prev_hash"], prev_hash)
            prev_hash = record.event["sha256"]


if __name__ == "__main__":
    unittest.main()


class BbTelemetryIsolationTests(unittest.TestCase):
    """M-1: telemetry.jsonl carries counts only; B-b event kinds never leak in."""

    def test_bb_event_kinds_never_enter_telemetry(self):
        import tempfile

        from arena.runtime import events, telemetry

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp)
            stream = run_dir / "events.jsonl"
            for kind in (
                "BASELINE_FROZEN",
                "DISPUTE_RECORDED",
                "JUDGE_REVIEW_RECORDED",
                "ARBITRATION_RECORDED",
                "DEEP_REVIEW_COMPLETED",
                "BUILD_APPLY_PLANNED",
                "EXPORT_REFUSED",
                "RESULT_FROZEN",
            ):
                events.append(
                    stream,
                    kind,
                    {"probe": 1},
                    idempotency_key=f"probe:{kind}",
                    stream_id="run-1",
                    run_id="run-1",
                )
            store = telemetry.TelemetryStore(run_dir)
            store.record(kind="metrics", slot="run", summary="aggregated counts")
            store.close()
            raw = (run_dir / "telemetry.jsonl").read_text()
            for kind in (
                "BASELINE_FROZEN",
                "DISPUTE_RECORDED",
                "JUDGE_REVIEW_RECORDED",
                "ARBITRATION_RECORDED",
                "DEEP_REVIEW_COMPLETED",
                "BUILD_APPLY_PLANNED",
                "EXPORT_REFUSED",
                "RESULT_FROZEN",
            ):
                self.assertNotIn(kind, raw)


if __name__ == "__main__":
    unittest.main()
