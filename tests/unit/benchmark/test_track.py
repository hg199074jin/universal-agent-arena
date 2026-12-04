"""D02: Track freezing, trials (failed attempts kept), regression gates (D-T04/05)."""
import json
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.track import (
    TrackConflict,
    TrackError,
    TrialError,
    create_track,
    create_trial,
    load_track,
    regression_gate,
)


CASE = {"case_id": "audit-case", "version": "1.0.0", "input_hash": "a" * 64, "oracle_version": "v1"}


class TrackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _track(self):
        return create_track(self.root, track_id="audit-track", version="1.0.0",
                            case_refs=[dict(CASE)], rubric="r", acceptance="a",
                            trial_policy={"budget": 3, "seed": 42})

    def test_track_freezes_hashes_and_policy(self):
        track = self._track()
        self.assertEqual(track["case_refs"][0]["case_id"], "audit-case")
        self.assertTrue(track["rubric_hash"])
        self.assertTrue(track["acceptance_hash"])
        self.assertTrue(track["track_hash"])
        self.assertEqual(track["trial_policy"]["seed"], 42)
        persisted = load_track(self.root, "audit-track", "1.0.0")
        self.assertEqual(persisted["track_hash"], track["track_hash"])

    def test_trial_records_fingerprint_and_keeps_failures(self):
        self._track()
        trial = create_trial(self.root, track_id="audit-track", version="1.0.0",
                             case_id="audit-case", seed=42, status="failed",
                             failures=[{"phase": "verify", "reason": "worker timeout"}],
                             observed_model="fake-model")
        self.assertEqual(trial["status"], "failed")
        self.assertEqual(trial["failures"][0]["reason"], "worker timeout")
        self.assertTrue(trial["config_fingerprint"])
        self.assertFalse(trial["seed_deviation"])

    def test_seed_deviation_marked_non_comparable(self):
        self._track()
        trial = create_trial(self.root, track_id="audit-track", version="1.0.0",
                            case_id="audit-case", seed=99)
        self.assertTrue(trial["seed_deviation"])
        self.assertFalse(trial["frozen_comparable"])

    def test_invalid_status_refused(self):
        self._track()
        with self.assertRaises(TrialError):
            create_trial(self.root, track_id="audit-track", version="1.0.0",
                        case_id="audit-case", status="bogus")

    def test_regression_refuses_dropped_and_drifted(self):
        second = {"case_id": "second-case", "version": "1.0.0",
                  "input_hash": "b" * 64, "oracle_version": "v1"}
        create_track(self.root, track_id="audit-track", version="1.0.0",
                     case_refs=[dict(CASE)], rubric="r", acceptance="a",
                     trial_policy={"budget": 3, "seed": 42})
        create_track(self.root, track_id="audit-track", version="2.0.0",
                     case_refs=[dict(CASE), dict(second)], rubric="r",
                     acceptance="a", trial_policy={"budget": 3, "seed": 42})
        report = regression_gate(self.root, track_id="audit-track",
                                old_version="1.0.0", new_version="2.0.0")
        self.assertTrue(report["passed"])

        # dropped case
        create_track(self.root, track_id="audit-track", version="3.0.0",
                     case_refs=[dict(CASE)], rubric="r", acceptance="a",
                     trial_policy={"budget": 3, "seed": 42})
        with self.assertRaises(TrackConflict):
            regression_gate(self.root, track_id="audit-track",
                           old_version="2.0.0", new_version="3.0.0")

        # oracle drift (same case id, changed oracle content version)
        drifted = dict(CASE, oracle_version="v2")
        create_track(self.root, track_id="audit-track", version="4.0.0",
                     case_refs=[drifted], rubric="r", acceptance="a",
                     trial_policy={"budget": 3, "seed": 42})
        with self.assertRaises(TrackConflict):
            regression_gate(self.root, track_id="audit-track",
                           old_version="3.0.0", new_version="4.0.0")


if __name__ == "__main__":
    unittest.main()
