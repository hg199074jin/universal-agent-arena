"""P01 PoC: authoritative event stream — locks, hash chain, read boundary, recovery.

Run: PYTHONPATH=scripts python3 -m unittest tests.unit.runtime.test_poc_events -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.runtime import events
from arena.runtime.events import (
    CorruptStream,
    EventStreamError,
    IdempotencyConflict,
    append,
    last_record,
    replay,
    expected_version,
)


HELPER = Path(__file__).resolve().parents[2] / "fixtures" / "poc" / "helper_append.py"
ROOT = Path(__file__).resolve().parents[3]


class ChainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stream = Path(self.tmp.name) / "run.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_chain_seq_hash_prev(self):
        first = append(self.stream, "RUN_CREATED", {"task_hash": "a" * 64})
        second = append(self.stream, "INPUT_FROZEN", {"input_manifest_ref": "x"})
        self.assertEqual(first.seq, 1)
        self.assertIsNone(first.event["prev_hash"])
        self.assertEqual(second.seq, 2)
        self.assertEqual(second.event["prev_hash"], first.event["sha256"])
        records = replay(self.stream)
        self.assertEqual([r.seq for r in records], [1, 2])
        for record in records:
            calc = events._line_sha256(
                events.canonical({k: v for k, v in record.event.items() if k != "sha256"})
            )
            self.assertEqual(record.event["sha256"], calc)

    def test_idempotency_same_key_same_payload(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        again = append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        self.assertEqual(again.seq, 1)
        self.assertEqual(len(replay(self.stream)), 1)

    def test_idempotency_conflict_on_different_payload(self):
        append(self.stream, "RUN_CREATED", {"n": 1}, idempotency_key="k1")
        with self.assertRaises(IdempotencyConflict):
            append(self.stream, "RUN_CREATED", {"n": 2}, idempotency_key="k1")

    def test_corrupt_middle_line_fails_closed(self):
        append(self.stream, "RUN_CREATED", {"n": 1})
        append(self.stream, "INPUT_FROZEN", {"n": 2})
        lines = self.stream.read_text().splitlines()
        event = json.loads(lines[1])
        event["payload"]["n"] = 999  # tampered without rehashing
        self.stream.write_text("\n".join([lines[0], events.canonical(event)]) + "\n")
        with self.assertRaises(CorruptStream):
            replay(self.stream)
        # fail-closed: no further appends on a corrupt stream
        with self.assertRaises(CorruptStream):
            append(self.stream, "X", {"n": 3})

    def test_torn_tail_backed_up_and_truncated(self):
        append(self.stream, "RUN_CREATED", {"n": 1})
        with self.stream.open("ab") as handle:
            handle.write(b'{"seq":2,"kind":"torn"')  # no LF
        with self.assertRaises(EventStreamError) as ctx:
            replay(self.stream, recovery=True)
        self.assertIn("torn tail recovered", str(ctx.exception))
        records = replay(self.stream)
        self.assertEqual([r.seq for r in records], [1])
        backups = list(self.stream.parent.glob(self.stream.name + ".recovery-tail-*"))
        self.assertEqual(len(backups), 1)
        self.assertIn(b'{"seq":2,"kind":"torn"', backups[0].read_bytes())

    def test_expected_version_tracks_last_seq(self):
        self.assertEqual(expected_version(self.stream), 0)
        append(self.stream, "RUN_CREATED", {"n": 1})
        append(self.stream, "INPUT_FROZEN", {"n": 2})
        self.assertEqual(expected_version(self.stream), 2)


class TwoProcessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.stream = Path(self.tmp.name) / "run.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_two_real_processes_append_without_gap_or_dup(self):
        per_process = 25
        env = dict(os.environ, PYTHONPATH=str(ROOT / "scripts"))
        processes = [
            subprocess.Popen(
                [
                    sys.executable,
                    str(HELPER),
                    str(self.stream),
                    str(per_process),
                    str(index),
                ],
                env=env,
                stdin=subprocess.DEVNULL,
            )
            for index in range(2)
        ]
        for process in processes:
            self.assertEqual(process.wait(), 0, process.stderr.read() if process.stderr else "")
        records = replay(self.stream)
        seqs = [r.seq for r in records]
        self.assertEqual(len(records), per_process * 2)
        self.assertEqual(seqs, list(range(1, per_process * 2 + 1)))
        # Chain validates across the whole interleaved stream.
        prev_hash = None
        for record in records:
            self.assertEqual(record.event["prev_hash"], prev_hash)
            prev_hash = record.event["sha256"]


if __name__ == "__main__":
    unittest.main()
