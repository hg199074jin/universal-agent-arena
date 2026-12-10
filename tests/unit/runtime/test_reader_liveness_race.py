"""F-R05b (V3): a reader's liveness probe must never kill a healthy run.

Real race found by the V3 full-suite run (`tests/e2e/test_cli_compat` flaked
from AWAITING_JUDGE to INTERRUPTED): `refresh_run_state` derived the state,
THEN probed whether the runner process was alive. A reader holding a manifest
snapshot from mid-flight (state=RUNNING) could therefore observe a producer that
had already finished the whole run (stream at JUDGING, view AWAITING_JUDGE) and
exited — and then commit JUDGING -> INTERRUPTED, a legal state-machine edge that
permanently destroyed a fully-produced run awaiting an operator.

The order is the contract: probe liveness first, then decide on a snapshot that
cannot move any more (a dead producer writes nothing).
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

from arena.manifest import create_run
from arena.process import pid_start_token
from arena.runner import load_run, refresh_run_state, status_run
from arena.runtime.lifecycle import canonical_state, transition_run


class ReaderLivenessRaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _run_at(self, *states):
        run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        for state in states:
            transition_run(run, state)
        return run

    def _dead_runner(self, run):
        run.manifest["runner"] = {"pid": 999999, "start_token": "gone"}
        run.save_manifest()

    def test_stale_reader_never_interrupts_a_produced_run(self):
        # Authoritative chain already reached JUDGING (packet built: the run is
        # waiting on the operator), but this reader loaded a stale RUNNING view.
        run = self._run_at("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING")
        for state in ("CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(run, state)
        self._dead_runner(run)
        stale = load_run(self.root, run.manifest["run_id"])
        stale.manifest["state"] = "RUNNING"
        stale.manifest["run_state"] = "RUNNING"
        stale.save_manifest()

        reader = load_run(self.root, run.manifest["run_id"])
        refresh_run_state(reader)

        final = load_run(self.root, run.manifest["run_id"])
        self.assertNotEqual(canonical_state(final), "INTERRUPTED")
        self.assertEqual(canonical_state(final), "JUDGING")

    def test_dead_runner_during_active_work_is_still_interrupted(self):
        # The fix must not weaken genuine orphan detection: a run whose
        # producer died while still working has to fail closed.
        run = self._run_at("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING")
        self._dead_runner(run)
        status = status_run(self.root, run.manifest["run_id"])
        self.assertEqual(status["state"], "INTERRUPTED")

    def test_live_runner_is_never_interrupted(self):
        run = self._run_at("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING")
        run.manifest["runner"] = {"pid": os.getpid(), "start_token": pid_start_token(os.getpid())}
        run.save_manifest()
        status = status_run(self.root, run.manifest["run_id"])
        self.assertEqual(status["state"], "RUNNING")

    def test_terminal_run_is_never_interrupted(self):
        run = self._run_at("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING")
        for state in ("CANDIDATES_FROZEN", "VERIFYING", "JUDGING", "VERDICT_FROZEN", "COMPLETED"):
            transition_run(run, state)
        self._dead_runner(run)
        status = status_run(self.root, run.manifest["run_id"])
        self.assertEqual(status["state"], "COMPLETED")
        events = [
            json.loads(line)["payload"]
            for line in (run.run_dir / "events.jsonl").read_text().splitlines()
            if json.loads(line)["kind"] == "RUN_STATE_CHANGED"
        ]
        self.assertFalse([event for event in events if event.get("to") == "INTERRUPTED"])

    def test_a_deep_run_that_died_mid_review_is_not_left_a_zombie(self):
        """F14: a Deep producer that died inside the chain left a zombie JUDGING.

        The Standard review record is written BEFORE the Deep chain starts, so
        its presence proved nothing about Deep. The run sat in JUDGING forever:
        freeze refuses an incomplete Deep, and the orphan probe saw a "recorded"
        review so it never interrupted. It must be recognised as orphaned.
        """
        run = self._run_at("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING")
        for state in ("CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(run, state)
        run.manifest["strategy"] = "review"
        run.manifest["review_depth"] = "Deep"
        run.manifest.setdefault("review", {})["completed"] = True  # Standard finished
        run.save_manifest()
        # The Standard review record exists — but Deep never wrote its outcome.
        review_dir = run.run_dir / "review"
        review_dir.mkdir(parents=True, exist_ok=True)
        (review_dir / "report.json").write_text(json.dumps({"completed": True}))
        self.assertNotIn("deep", run.manifest["review"])
        self._dead_runner(run)

        status = status_run(self.root, run.manifest["run_id"])
        self.assertEqual(
            status["state"], "INTERRUPTED",
            "a Deep run whose producer died inside the chain was left in JUDGING",
        )

    def test_a_finished_deep_run_is_never_interrupted(self):
        """The F14 guard must not interrupt a Deep run that really finished."""
        run = self._run_at("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING")
        for state in ("CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(run, state)
        run.manifest["strategy"] = "review"
        run.manifest["review_depth"] = "Deep"
        run.manifest["review"] = {"completed": True, "deep": {"completed": False, "incomplete": True}}
        run.save_manifest()
        review_dir = run.run_dir / "review"
        review_dir.mkdir(parents=True, exist_ok=True)
        (review_dir / "report.json").write_text(json.dumps({"completed": True}))
        self._dead_runner(run)

        status = status_run(self.root, run.manifest["run_id"])
        # An honestly INCOMPLETE Deep is a delivered outcome: the run waits for
        # the operator (who may re-run or freeze with the incompleteness visible).
        self.assertEqual(status["state"], "JUDGING")

    def test_operator_gate_state_in_the_view_is_never_interrupted(self):
        """AWAITING_JUDGE / AWAITING_INTEGRATION are operator-facing COMPAT
        states: they are not valid edges of the run machine, so the DERIVED
        state legitimately stays VERIFYING while the run waits on a human.

        Gating recovery on the derived state alone therefore flipped a team run
        sitting at the integration gate to INTERRUPTED — destroying the operator
        handover the run exists to produce. The dead producer had already
        delivered; the gate state in the view is what protects it.
        """
        for gate in ("AWAITING_JUDGE", "AWAITING_INTEGRATION"):
            with self.subTest(gate=gate):
                run = self._run_at("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
                                   "CANDIDATES_FROZEN", "VERIFYING")
                self._dead_runner(run)
                # The compat state lands in the view only (as _set_run_state
                # records when the edge is not machine-valid).
                manifest = json.loads(run.manifest_path.read_text())
                manifest["state"] = gate
                run.manifest_path.write_text(json.dumps(manifest))
                self.assertEqual(canonical_state(load_run(self.root, run.manifest["run_id"])), "VERIFYING")

                status = status_run(self.root, run.manifest["run_id"])

                self.assertEqual(status["state"], gate)
                self.assertNotEqual(status["authoritative_state"], "INTERRUPTED")


if __name__ == "__main__":
    unittest.main()
