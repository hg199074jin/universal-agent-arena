"""Phase R follow-up / S12 / F-R14: CAS + idempotency at the authoritative stream.

The per-instance Web mutex is not the guarantee — the authoritative stream is.
These tests exercise events.append directly (the Core boundary every mutation
goes through) with REAL separate OS processes.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from arena.runtime.events import (
    VersionConflict,
    append,
    expected_version,
    replay,
)

ROOT = Path(__file__).resolve().parents[3]

CAS_WORKER = textwrap.dedent(
    """
    import sys
    sys.path.insert(0, {root!r})
    from pathlib import Path
    from arena.runtime.events import VersionConflict, append

    stream, barrier_dir, me, expected = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
    barrier_dir.mkdir(parents=True, exist_ok=True)
    (barrier_dir / me).write_text("ready")
    import time
    deadline = time.time() + 30
    while time.time() < deadline and len(list(barrier_dir.glob("p*"))) < 2:
        time.sleep(0.01)
    try:
        record = append(
            stream, "RUN_STATE_CHANGED", {{"from": "RUNNING", "to": "COMPLETED", "by": me}},
            idempotency_key="mut:" + me, run_id="r1", expected_version=expected,
        )
        print("APPENDED seq=" + str(record.seq))
    except VersionConflict as exc:
        print("CONFLICT expected=" + str(exc.expected) + " actual=" + str(exc.actual))
    """
)


class StreamCasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.stream = self.root / "events.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def _seed(self):
        append(self.stream, "RUN_CREATED", {"run_id": "r1"}, idempotency_key="k1", run_id="r1")
        append(self.stream, "RUN_STATE_CHANGED", {"from": "CREATED", "to": "PREFLIGHT"},
               idempotency_key="k2", run_id="r1")

    def test_version_conflict_on_stale_write(self):
        self._seed()
        current = expected_version(self.stream)
        self.assertEqual(current, 2)
        append(self.stream, "RUN_STATE_CHANGED", {"from": "PREFLIGHT", "to": "INPUT_FROZEN"},
               idempotency_key="k3", run_id="r1", expected_version=2)
        with self.assertRaises(VersionConflict) as ctx:
            append(self.stream, "RUN_STATE_CHANGED", {"from": "PREFLIGHT", "to": "QUEUED"},
                   idempotency_key="k4", run_id="r1", expected_version=2)
        self.assertEqual((ctx.exception.expected, ctx.exception.actual), (2, 3))
        self.assertEqual(expected_version(self.stream), 3, "a refused write must not append")

    def test_replay_returns_original_even_when_version_moved(self):
        self._seed()
        first = append(self.stream, "RUN_STATE_CHANGED", {"from": "PREFLIGHT", "to": "INPUT_FROZEN"},
                       idempotency_key="k3", run_id="r1", expected_version=2)
        append(self.stream, "RUN_STATE_CHANGED", {"from": "INPUT_FROZEN", "to": "QUEUED"},
               idempotency_key="k4", run_id="r1")
        # Same idempotency key, same payload, now STALE expected_version: the
        # legitimate replay must still return the original record.
        replay_record = append(
            self.stream, "RUN_STATE_CHANGED", {"from": "PREFLIGHT", "to": "INPUT_FROZEN"},
            idempotency_key="k3", run_id="r1", expected_version=2,
        )
        self.assertEqual(replay_record.seq, first.seq)
        self.assertEqual(expected_version(self.stream), 4, "replay must not append")

    def test_bool_and_negative_versions_are_rejected(self):
        self._seed()
        for bad in (True, False):
            with self.assertRaises(Exception):
                append(self.stream, "RUN_STATE_CHANGED", {"x": 1},
                       idempotency_key=f"bad{str(bad).lower()}", run_id="r1", expected_version=bad)
        with self.assertRaises(Exception):
            append(self.stream, "RUN_STATE_CHANGED", {"x": 2},
                   idempotency_key="badneg", run_id="r1", expected_version=-1)
        self.assertEqual(expected_version(self.stream), 2)

    def test_two_os_processes_same_version_append_at_most_once(self):
        self._seed()
        barrier = self.root / "bar"
        script = self.root / "cas_worker.py"
        script.write_text(CAS_WORKER.format(root=str(ROOT / "scripts")))
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "scripts")
        handles = [
            subprocess.Popen(
                [sys.executable, str(script), str(self.stream), str(barrier), f"p{i}", "2"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            for i in (1, 2)
        ]
        outs = []
        for handle in handles:
            stdout, stderr = handle.communicate(timeout=120)
            self.assertEqual(handle.returncode, 0, stderr)
            outs.extend(stdout.splitlines())
        appended = [line for line in outs if line.startswith("APPENDED")]
        conflicts = [line for line in outs if line.startswith("CONFLICT")]
        self.assertEqual(len(appended), 1, outs)
        self.assertEqual(len(conflicts), 1, outs)
        self.assertEqual(expected_version(self.stream), 3)
        self.assertEqual(len(replay(self.stream)), 3)


if __name__ == "__main__":
    unittest.main()
