"""Phase R round-3 review follow-ups (N1-N4): the reviewer's Important
residuals after the PASS verdict on the round-2 scope. Each test fails
against the pre-fix code (negative-control semantics)."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.aggregation import resolve_oracle_points
from arena.benchmark.comparison import V1_BASELINE_SHA, _git_head, run_three_arms


class N1V1IdentityTests(unittest.TestCase):
    """N1: path equality is NOT identity — the observed git HEAD must equal
    the frozen baseline SHA, or arm B is BLOCKED (never V3-as-V1)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Arms A/C run start_run, which reads the frozen task + source files.
        (self.root / "t.md").write_text("# task\n")
        src = self.root / "s.md"
        src.mkdir()
        (src / "input.txt").write_text("# source\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_git_head_reports_observed_sha(self):
        # Fake runner seam: the reported SHA is whatever git observed.
        calls = []

        def fake_runner(cmd, **kw):
            calls.append(cmd)
            class R:
                returncode = 0
                stdout = "2a441d3deadbeef\n"
            return R()

        observed = _git_head(Path("/tmp/v1"), runner=fake_runner)
        self.assertEqual(observed, "2a441d3deadbeef")
        self.assertEqual(calls[0][:3], ["git", "-C", "/tmp/v1"])

    def test_git_head_none_when_git_fails(self):
        class Broken:
            returncode = 128
            stdout = ""

        self.assertIsNone(_git_head(Path("/tmp/v1"), runner=lambda *a, **k: Broken()))

    def test_sibling_checkout_of_this_repo_is_refused(self):
        # A DIFFERENT path, SAME repo (any other checkout of universal-agent-
        # arena) passes the old path-equality check but must be refused by the
        # HEAD check: its HEAD is the V3 program head, not the frozen V1 SHA.
        fake_v1 = Path(self.tmp.name) / "sibling-checkout"
        fake_v1.mkdir()
        (fake_v1 / "scripts").mkdir()
        (fake_v1 / "scripts" / "arena.py").write_text("# sibling checkout\n")

        def fake_runner(cmd, **kw):
            class R:
                returncode = 0
                # The V3 program head — NOT the frozen V1 baseline.
                stdout = "a06ff7e4ecd0622eac334e8a24feeacd5c056ebc\n"
            return R()

        arms = run_three_arms(
            self.root, task=Path(self.root / "t.md"), source=Path(self.root / "s.md"),
            v1_root=fake_v1, agent_command="/bin/true", _git_runner=fake_runner,
        )
        v1 = arms["v1"]
        self.assertEqual(v1["state"], "BLOCKED_EXTERNAL")
        self.assertIn("a06ff7e4ecd0622eac334e8a24feeacd5c056ebc", v1["reason"])
        self.assertIn(V1_BASELINE_SHA, v1["reason"])

    def test_real_git_repo_with_wrong_head_is_refused(self):
        # Integration with real git: a fresh repo whose HEAD is not the
        # frozen baseline must never execute as arm B.
        repo = Path(self.tmp.name) / "not-v1"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"],
                       check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"],
                       check=True)
        (repo / "f.txt").write_text("x")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-qm", "x"], check=True)
        arms = run_three_arms(
            self.root, task=Path(self.root / "t.md"), source=Path(self.root / "s.md"),
            v1_root=repo, agent_command="/bin/true",
        )
        self.assertEqual(arms["v1"]["state"], "BLOCKED_EXTERNAL")
        self.assertNotIn("v1_sha", arms["v1"])


class N2N3ReaderLivenessTests(unittest.TestCase):
    """N2: wait_run ends on the AUTHORITATIVE terminal state even when the
    compatibility view lags. N3: recovery never flips an authoritatively
    terminal run to INTERRUPTED."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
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
        self.tmp = tempfile.TemporaryDirectory()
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
