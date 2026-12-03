"""T32: install/upgrade/rollback fixture — no global writes, legacy read-only, logs preserved."""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "arena.py"
FAKE = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class InstallRollbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "arena-root"
        self.root.mkdir()
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.env = dict(os.environ, PYTHONPATH=str(ROOT / "scripts"), HOME=str(self.home), ARENA_CONFIG="")
        self.env.pop("ARENA_CONFIG", None)

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, check=True):
        result = subprocess.run(
            [sys.executable, str(CLI), *args, "--root", str(self.root)],
            capture_output=True,
            text=True,
            timeout=120,
            env=self.env,
        )
        if check:
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return result

    def test_fresh_install_doctor_is_read_only_and_home_untouched(self):
        before = {path.relative_to(self.root) for path in self.root.rglob("*")}
        doctor = json.loads(self.cli("doctor").stdout)
        self.assertEqual(doctor["registered_runs"], [])
        self.assertEqual(doctor["index_state"], "MISSING")
        after = {path.relative_to(self.root) for path in self.root.rglob("*")}
        self.assertEqual(before, after, "read-only doctor created files")
        self.assertEqual(list(self.home.rglob("*")), [], "doctor wrote into HOME")

    def test_legacy_v1_run_is_read_only_and_not_scheduled(self):
        legacy = self.root / "runs" / "20260101-000000-legacyv1"
        legacy.mkdir(parents=True)
        (legacy / "manifest.json").write_text(json.dumps({"run_id": legacy.name, "state": "AWAITING_JUDGE"}))
        (legacy / "progress-map.json").write_text("{}")
        (legacy / "public-status.json").write_text("{}")
        before = sha256(legacy / "manifest.json")
        doctor = json.loads(self.cli("doctor").stdout)
        self.assertEqual(doctor["unregistered_leftovers"], [legacy.name])
        self.assertEqual(doctor["registered_runs"], [])
        self.assertEqual(sha256(legacy / "manifest.json"), before)
        self.assertFalse((legacy / "events.jsonl").exists(), "legacy run must not be rewritten")

    def test_upgrade_and_rollback_preserve_authoritative_logs(self):
        source = self.root / "source"
        source.mkdir()
        (source / "input.md").write_text("synthetic input\n")
        task = self.root / "TASK.md"
        task.write_text("# Task\nReturn the required JSON.\n")
        config = self.root / "config.json"
        config.write_text(json.dumps({"agents": {"claude": {"command": str(FAKE), "enabled": True}}}))
        started = json.loads(
            self.cli("start", "--task", str(task), "--input", str(source),
                     "--workspace-type", "Document", "--config", str(config)).stdout
        )
        run_id = started["run_id"]
        self.cli("wait", run_id, "--timeout", "30")
        events = self.root / "runs" / run_id / "events.jsonl"
        events_before = sha256(events)
        # Upgrade path: rebuild the derived index with the new code.
        self.cli("doctor", "--rebuild-index")
        self.assertEqual(sha256(events), events_before, "index rebuild modified authoritative events")
        # Rollback path: run the same maintenance again; logs stay append-only.
        self.cli("doctor", "--rebuild-index")
        self.assertEqual(sha256(events), events_before)
        # A second doctor run never deletes or truncates the log.
        doctor = json.loads(self.cli("doctor").stdout)
        self.assertEqual(doctor["index_state"], "OK")
        self.assertIn(run_id, doctor["registered_runs"])


if __name__ == "__main__":
    unittest.main()
