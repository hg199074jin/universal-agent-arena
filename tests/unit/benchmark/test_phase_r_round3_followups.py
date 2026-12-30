"""Phase R round-3 review follow-ups (N1-N4): the reviewer's Important
residuals after the PASS verdict on the round-2 scope. Each test fails
against the pre-fix code (negative-control semantics)."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.aggregation import resolve_oracle_points
from arena.benchmark.comparison import V1_BASELINE_SHA, v1_identity


class N1V1IdentityTests(unittest.TestCase):
    """N1: path equality is NOT identity — the observed git HEAD must equal
    the frozen baseline SHA (full 40 chars), the tree must stay clean, and the
    V1 CLI must exist, or arm B is BLOCKED (never V3-as-V1)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "v1"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / "scripts" / "arena.py").write_text("# v1 cli\n")
        self._git("init", "-q")
        self._git("config", "user.email", "t@t")
        self._git("config", "user.name", "t")
        self._git("add", ".")
        self._git("commit", "-qm", "v1")
        self.head = self._head()

    def tearDown(self):
        self.tmp.cleanup()

    def _git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.repo), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
        )

    def _head(self) -> str:
        return self._git("rev-parse", "HEAD").stdout.strip()

    def test_the_frozen_baseline_is_a_full_sha(self):
        # Identity is a full 40-hex commit, never a short prefix.
        self.assertEqual(len(V1_BASELINE_SHA), 40)
        int(V1_BASELINE_SHA, 16)

    def test_identity_is_the_observed_full_head(self):
        identity = v1_identity(self.repo, self.head)
        self.assertTrue(identity["ok"], identity.get("reason"))
        self.assertEqual(identity["head"], self.head)
        self.assertTrue(identity["clean"])

    def test_a_short_prefix_is_not_identity(self):
        # The same commit by an abbreviated name is still refused.
        short = v1_identity(self.repo, self.head[:7])
        self.assertFalse(short["ok"])
        self.assertIn("not the frozen baseline", short["reason"])
        self.assertIn(self.head, short["reason"])

    def test_another_checkout_at_a_different_head_is_refused(self):
        # A DIFFERENT path holding another repo's HEAD (e.g. the V3 program
        # head) passes any path check but must fail the HEAD check.
        other_sha = "a06ff7e4ecd0622eac334e8a24feeacd5c056ebc"
        identity = v1_identity(self.repo, other_sha)
        self.assertFalse(identity["ok"])
        self.assertIn(self.head, identity["reason"])
        self.assertIn(other_sha, identity["reason"])

    def test_a_dirty_baseline_is_refused(self):
        (self.repo / "scripts" / "arena.py").write_text("# modified\n")
        identity = v1_identity(self.repo, self.head)
        self.assertFalse(identity["ok"])
        self.assertIn("dirty", identity["reason"])

    def test_a_checkout_without_the_v1_cli_is_refused(self):
        (self.repo / "scripts" / "arena.py").unlink()
        self._git("add", "-A")
        self._git("commit", "-qm", "drop cli")
        identity = v1_identity(self.repo, self._head())
        self.assertFalse(identity["ok"])
        self.assertIn("CLI not found", identity["reason"])

    def test_a_missing_root_is_refused_with_a_reason(self):
        identity = v1_identity(self.root / "absent", self.head)
        self.assertFalse(identity["ok"])
        self.assertIn("does not exist", identity["reason"])


class N2N3ReaderLivenessTests(unittest.TestCase):
    """N2: wait_run ends on the AUTHORITATIVE terminal state even when the
    compatibility view lags. N3: recovery never flips an authoritatively
    terminal run to INTERRUPTED."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        # Arms A/C run start_run, which reads the frozen task + source files.
        (self.root / "t.md").write_text("# task\n")
        src = self.root / "s.md"
        src.mkdir()
        (src / "input.txt").write_text("# source\n")
        self.run_dir = self.root / "runs" / "r-late-view"
        self.run_dir.mkdir(parents=True)
        self.manifest = {
            "run_id": "r-late-view", "state": "RUNNING", "run_state": "RUNNING",
            "race_type": "Mission", "workspace_type": "Document",
            "review_depth": "Standard", "blind_state": "SEALED",
            "workers": {}, "integrity_events": [],
            "runner": {"pid": 999999, "start_token": "tok"},
        }
        (self.run_dir / "manifest.json").write_text(json.dumps(self.manifest))
        (self.run_dir / "progress-map.json").write_text("{}")
        # The producer appended the terminal transition (authority) but the
        # manifest view still says RUNNING — the exact crash window N2 covers.
        from arena.runtime.events import append as append_event

        base = self.run_dir / "events.jsonl"
        append_event(base, "RUN_CREATED", {"run_id": "r-late-view"},
                     idempotency_key="k1", run_id="r-late-view")
        append_event(base, "RUN_STATE_CHANGED", {"from": "RUNNING", "to": "COMPLETED"},
                     idempotency_key="k2", run_id="r-late-view")

    def tearDown(self):
        self.tmp.cleanup()

    def test_wait_run_ends_on_authoritative_terminal(self):
        import time

        from arena.runner import wait_run

        started = time.monotonic()
        status = wait_run(self.root, "r-late-view", timeout=10)
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 5, "wait_run hung on a stale view")
        self.assertEqual(status["authoritative_state"], "COMPLETED")
        self.assertEqual(status["state"], "RUNNING")  # view honestly lags

    def test_refresh_never_flips_terminal_run_to_interrupted(self):
        before = (self.run_dir / "manifest.json").read_bytes()
        from arena.runner import refresh_run_state, load_run

        run = refresh_run_state(load_run(self.root, "r-late-view"))
        self.assertEqual(run.manifest["state"], "RUNNING")
        after = (self.run_dir / "manifest.json").read_bytes()
        self.assertEqual(before, after, "N3: terminal run was mutated by the read path")


class N4OracleFailClosedTests(unittest.TestCase):
    """N4: a CORRUPT golden stream must never be silently mistaken for
    "no oracle" (that would quietly disable false-positive accounting)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        # Arms A/C run start_run, which reads the frozen task + source files.
        (self.root / "t.md").write_text("# task\n")
        src = self.root / "s.md"
        src.mkdir()
        (src / "input.txt").write_text("# source\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_corrupt_golden_stream_propagates(self):
        from arena.runtime.events import CorruptStream

        catalog = self.root / "benchmark" / "golden-catalog.jsonl"
        catalog.parent.mkdir(parents=True)
        # Tampered line: valid JSON but broken event envelope.
        catalog.write_text(json.dumps({"kind": "GOLDEN_CASE_CONFIRMED"}) + "\n")
        with self.assertRaises(CorruptStream):
            resolve_oracle_points(self.root)

    def test_missing_golden_stream_is_honestly_empty(self):
        self.assertEqual(resolve_oracle_points(self.root), [])


if __name__ == "__main__":
    unittest.main()
