"""Phase R / R05: independent baseline must not derive from candidates.

RED first: freeze_baseline(run_dir, candidate_hash=...) hashed ONLY the
candidate hash — two different candidates produced different baselines,
and the baseline content leaked candidate material through the hash.
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.baseline import freeze_baseline


class R05IndependentBaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name) / "run"
        self.run_dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _freeze(self, candidate_hash, **overrides):
        inputs = {
            "task_hash": "t" * 64,
            "input_snapshot_hash": "i" * 64,
            "rubric_hash": "r" * 32,
            "extractor_version": "1.0",
        }
        inputs.update(overrides)
        return freeze_baseline(self.run_dir, candidate_hash=candidate_hash, **inputs)

    def test_baseline_same_for_different_candidates(self):
        # R-T17: baseline content covers task/input/rubric/extractor — NOT the
        # candidate. Two different candidates on identical inputs freeze ONE
        # identical baseline.
        first = self._freeze("candidate-A" + "0" * 28)
        second_dir = Path(self.tmp.name) / "run2"
        second_dir.mkdir(parents=True)
        second = freeze_baseline(
            second_dir,
            candidate_hash="candidate-B" + "1" * 28,
            task_hash="t" * 64,
            input_snapshot_hash="i" * 64,
            rubric_hash="r" * 32,
            extractor_version="1.0",
        )
        self.assertEqual(first["baseline_hash"], second["baseline_hash"])
        # Candidate hashes are bound SEPARATEly into JudgeReview, not the baseline.
        self.assertNotEqual(first["candidate_hash"], second["candidate_hash"])

    def test_private_oracle_cannot_enter_baseline(self):
        # R-T18: a private oracle must never reach the baseline request/content.
        # freeze_baseline exposes no oracle input at all — passing one is a
        # hard programming error, and the frozen record carries no oracle keys.
        with self.assertRaises(TypeError):
            freeze_baseline(
                self.run_dir, candidate_hash="c" * 32,
                task_hash="t" * 64, input_snapshot_hash="i" * 64,
                rubric_hash="r" * 32, extractor_version="1.0",
                oracle_hash="o" * 64,
            )
        record = self._freeze("c" * 32)
        frozen = json.loads((self.run_dir / "review" / "baseline" / "baseline.json").read_text())
        self.assertNotIn("oracle", json.dumps(frozen).lower())
        self.assertEqual(record["baseline_hash"], frozen["baseline_hash"])

    def test_baseline_changes_with_rubric_not_candidate(self):
        # Same candidate, different rubric → different baseline (rubric is
        # baseline content; candidate is not).
        first = self._freeze("candidate-A" + "0" * 28, rubric_hash="r" * 32)
        second_dir = Path(self.tmp.name) / "run3"
        second_dir.mkdir(parents=True)
        second = freeze_baseline(
            second_dir,
            candidate_hash="candidate-A" + "0" * 28,
            task_hash="t" * 64,
            input_snapshot_hash="i" * 64,
            rubric_hash="s" * 32,
            extractor_version="1.0",
        )
        self.assertNotEqual(first["baseline_hash"], second["baseline_hash"])

    def test_baseline_binds_extractor_and_input_versions(self):
        # Extractor/input version changes → baseline version changes even
        # when task and candidate stay identical.
        first = self._freeze("candidate-A" + "0" * 28, extractor_version="1.0")
        second_dir = Path(self.tmp.name) / "run4"
        second_dir.mkdir(parents=True)
        second = freeze_baseline(
            second_dir,
            candidate_hash="candidate-A" + "0" * 28,
            task_hash="t" * 64,
            input_snapshot_hash="j" * 64,
            rubric_hash="r" * 32,
            extractor_version="1.0",
        )
        self.assertNotEqual(first["baseline_hash"], second["baseline_hash"])
        baseline = json.loads((self.run_dir / "review" / "baseline" / "baseline.json").read_text())
        self.assertEqual(baseline["task_hash"], "t" * 64)
        self.assertEqual(baseline["rubric_hash"], "r" * 32)
        self.assertEqual(baseline["extractor_version"], "1.0")


if __name__ == "__main__":
    unittest.main()
