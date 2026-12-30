"""Phase R / R01: manifest is a compatibility view — the event stream is truth.

RED first (audit J15): canonical_state() returned run.manifest["run_state"]
verbatim, so a forged manifest bypassed freeze/reveal gates.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.manifest import create_run
from arena.runtime.lifecycle import canonical_state, freeze_inputs, transition_run
from arena.runner import load_run, status_run


class R01AuthorityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        transition_run(self.run, "PREFLIGHT")
        freeze_inputs(self.run, task_sha256="a" * 64)
        self.run_id = self.run.manifest["run_id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_forged_manifest_run_state_cannot_bypass_gate(self):
        # Events end at INPUT_FROZEN; a forged manifest claiming JUDGING must
        # not satisfy the freeze gate's canonical-state check.
        run = load_run(self.root, self.run_id)
        run.manifest["run_state"] = "JUDGING"
        run.save_manifest()
        forged = load_run(self.root, self.run_id)
        self.assertEqual(canonical_state(forged), "INPUT_FROZEN")

    def test_status_reports_derived_state_and_flags_mismatch(self):
        run = load_run(self.root, self.run_id)
        run.manifest["state"] = "COMPLETED"
        run.manifest["run_state"] = "COMPLETED"
        run.save_manifest()
        status = status_run(self.root, self.run_id)
        # The compatibility view is kept on disk but can never pass as truth:
        # the authoritative state is surfaced and the divergence is flagged.
        self.assertEqual(status["state"], "COMPLETED")
        self.assertEqual(status["authoritative_state"], "INPUT_FROZEN")
        events = [
            json.loads(line)
            for line in (self.root / "runs" / self.run_id / "events.jsonl").read_text().splitlines()
        ]
        kinds = [event["kind"] for event in events]
        self.assertIn("MANIFEST_STATE_MISMATCH", kinds)

    def test_missing_manifest_fails_closed_never_fabricates(self):
        # R-T04: with the manifest deleted only VERIFIABLE content may be
        # rebuilt; the read must fail closed (never invent a state). The event
        # stream alone is not a licence to fabricate a compatible view.
        (self.root / "runs" / self.run_id / "manifest.json").unlink()
        with self.assertRaises(OSError):
            status_run(self.root, self.run_id)
        self.assertFalse((self.root / "runs" / self.run_id / "manifest.json").exists())

    def test_direct_state_write_does_not_flap_live_read_path(self):
        # Regression: production writers that pre-date event coverage write
        # manifest state directly (update_public_status(state=...)). The read
        # path must flag — never flap — or wait_run never sees a terminal.
        from arena.manifest import update_public_status

        run = load_run(self.root, self.run_id)
        update_public_status(run, state="AWAITING_JUDGE")
        first = status_run(self.root, self.run_id)
        second = status_run(self.root, self.run_id)
        self.assertEqual(first["state"], "AWAITING_JUDGE")
        self.assertEqual(second["state"], "AWAITING_JUDGE")
        self.assertEqual(first["authoritative_state"], "INPUT_FROZEN")

    def test_legacy_run_without_event_stream_falls_back_to_manifest(self):
        # Old V1 runs have no events.jsonl: compatibility view stays readable,
        # never fabricated events.
        legacy_dir = self.root / "runs" / "legacy-run"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "manifest.json").write_text(json.dumps({
            "run_id": "legacy-run", "state": "COMPLETED", "run_state": "COMPLETED",
            "race_type": "Mission", "workspace_type": "Document",
            "review_depth": "Standard", "workers": {}, "integrity_events": [],
        }))
        (legacy_dir / "progress-map.json").write_text("{}")
        legacy = load_run(self.root, "legacy-run")
        self.assertEqual(canonical_state(legacy), "COMPLETED")

    def test_corrupt_stream_fails_closed(self):
        stream = self.root / "runs" / self.run_id / "events.jsonl"
        with stream.open("a", encoding="utf-8") as handle:
            handle.write('{"broken": true}\n')
        run = load_run(self.root, self.run_id)
        from arena.runtime.events import CorruptStream

        with self.assertRaises(CorruptStream):
            canonical_state(run)


    def test_cancel_refuses_forged_terminal_manifest_on_live_run(self):
        # R01 I3: forging manifest["state"]=COMPLETED on a live run must not
        # let cancel_run skip cancellation (the event stream says RUNNING).
        from arena.runtime.lifecycle import transition_run
        from arena.runner import cancel_run

        run = load_run(self.root, self.run_id)  # setUp ends at INPUT_FROZEN
        for state in ("QUEUED", "RUNNING"):
            transition_run(run, state)
        run = load_run(self.root, self.run_id)
        run.manifest["state"] = "COMPLETED"
        run.manifest["run_state"] = "COMPLETED"
        run.save_manifest()
        final = cancel_run(self.root, self.run_id)
        self.assertIn(final["state"], {"CANCELLED", "INTERRUPTED"}, final)
        self.assertNotEqual(final["state"], "COMPLETED")

    def test_run_existing_refuses_forged_running_manifest(self):
        # R01 I3: forging manifest["state"]="RUNNING" must not make a run whose
        # event stream is JUDGING executable again.
        from arena.runtime.lifecycle import transition_run
        from arena.runner import RunRecoveryError, run_existing

        run = load_run(self.root, self.run_id)  # setUp ends at INPUT_FROZEN
        for state in ("QUEUED", "RUNNING", "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(run, state)
        run = load_run(self.root, self.run_id)
        run.manifest["state"] = "RUNNING"
        run.manifest["run_state"] = "RUNNING"
        run.save_manifest()
        with self.assertRaises(RunRecoveryError):
            run_existing(self.root, self.run_id)

    def test_run_existing_refuses_forged_running_on_terminal_stream(self):
        from arena.runner import RunRecoveryError, run_existing

        run = load_run(self.root, self.run_id)
        run.manifest["state"] = "RUNNING"
        run.manifest["run_state"] = "RUNNING"
        run.save_manifest()
        # Event stream says INPUT_FROZEN -> not recoverable (not QUEUED/RUNNING).
        with self.assertRaises(RunRecoveryError):
            run_existing(self.root, self.run_id)

    def test_read_path_never_writes_manifest(self):
        # R01 CRITICAL regression: status_run must be a PURE read. Re-reading a
        # run whose manifest view lags the event stream must NOT write the
        # manifest back (a read-modify-write races the producing runner and can
        # regress its newer state — observed as a stalled live run).
        from arena.runtime.lifecycle import transition_run

        run = load_run(self.root, self.run_id)
        for state in ("QUEUED", "RUNNING", "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(run, state)
        manifest_path = self.root / "runs" / self.run_id / "manifest.json"

        # Simulate a reader holding a stale copy: make the view lag the stream.
        current = json.loads(manifest_path.read_text())
        current["run_state"] = "VERIFYING"
        current["state"] = "RESULTS_FROZEN"
        manifest_path.write_text(json.dumps(current))
        before_bytes = manifest_path.read_bytes()
        before_mtime = manifest_path.stat().st_mtime_ns

        status = status_run(self.root, self.run_id)

        self.assertEqual(status["authoritative_state"], "JUDGING")
        self.assertEqual(
            manifest_path.read_bytes(), before_bytes,
            "status_run rewrote the manifest (read path must be pure)",
        )
        self.assertEqual(manifest_path.stat().st_mtime_ns, before_mtime)


if __name__ == "__main__":
    unittest.main()
