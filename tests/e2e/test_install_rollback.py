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


def make_active(active: Path, target: Path) -> None:
    """Point the ``active`` install at one code version.

    POSIX uses a symlink. Windows symlinks need SeCreateSymbolicLink (Developer
    Mode or an elevated shell) and raise WinError 1314 without it, but a
    directory *junction* serves the same purpose and can be created by an
    ordinary user — so the fixture keeps testing the upgrade/rollback contract
    instead of skipping the only end-to-end install test on Windows.
    """
    if os.name != "nt":
        active.symlink_to(target)
        return
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(active), str(target)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise unittest.SkipTest(
            "no symlink privilege and no junction support: "
            f"{result.stdout}{result.stderr}".strip()
        )


def drop_active(active: Path) -> None:
    if os.name == "nt":
        os.rmdir(active)  # junctions are removed with rmdir, not unlink
    else:
        active.unlink()


class InstallRollbackTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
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
            text=True, encoding="utf-8", errors="replace",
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

    def test_versioned_install_upgrade_rollback_preserves_logs(self):
        """GA-002/T32: two identifiable code versions, real upgrade + rollback."""
        import shutil

        code_a = self.root / "code-a"
        code_b = self.root / "code-b"
        shutil.copytree(ROOT / "scripts", code_a / "scripts")
        shutil.copytree(ROOT / "schemas", code_a / "schemas")
        shutil.copytree(ROOT / "scripts", code_b / "scripts")
        shutil.copytree(ROOT / "schemas", code_b / "schemas")
        (code_b / "scripts" / "arena" / "version.py").write_text('__version__ = "3.1.1"\n')
        active = self.root / "active"
        make_active(active, code_a)

        def run_active(*args):
            return subprocess.run(
                [sys.executable, str(active / "scripts" / "arena.py"), *args, "--root", str(self.root)],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, env=self.env,
            )

        def version():
            result = subprocess.run(
                [sys.executable, str(active / "scripts" / "arena.py"), "--version"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=self.env,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        self.assertEqual(version(), "3.1.0")  # installed version A
        source = self.root / "source"
        source.mkdir()
        (source / "input.md").write_text("synthetic input\n")
        task = self.root / "TASK.md"
        task.write_text("# Task\nReturn the required JSON.\n")
        config = self.root / "config.json"
        config.write_text(json.dumps({"agents": {"claude": {"command": str(FAKE), "enabled": True}}}))
        started = run_active(
            "start", "--task", str(task), "--input", str(source),
            "--workspace-type", "Document", "--config", str(config),
        )
        self.assertEqual(started.returncode, 0, started.stderr)
        run_id = json.loads(started.stdout)["run_id"]
        waited = run_active("wait", run_id, "--timeout", "30")
        self.assertEqual(waited.returncode, 0, waited.stderr)
        events = self.root / "runs" / run_id / "events.jsonl"
        bytes_after_a = events.read_bytes()
        prefix_hash = hashlib.sha256(bytes_after_a).hexdigest()

        # Upgrade to version B and append authoritative events under B.
        drop_active(active)
        make_active(active, code_b)
        self.assertEqual(version(), "3.1.1")
        append_code = (
            "import sys\n"
            f"sys.path.insert(0, {str(code_b / 'scripts')!r})\n"
            "from pathlib import Path\n"
            "from arena.runtime.events import append\n"
            f"append(Path({str(events)!r}), 'DELIVERY_VALIDATED', "
            "{'fixture': 'b-version', 'version': '3.1.1'}, "
            "idempotency_key='fixture-b-event', "
            f"stream_id={run_id!r}, run_id={run_id!r})\n"
            "print('appended')\n"
        )
        appended = subprocess.run(
            [sys.executable, "-c", append_code], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, env=self.env
        )
        self.assertEqual(appended.returncode, 0, appended.stderr)
        bytes_after_b = events.read_bytes()
        self.assertGreater(len(bytes_after_b), len(bytes_after_a))
        self.assertTrue(bytes_after_b.startswith(bytes_after_a), "B rewrite of A-era log bytes")

        # Rollback to version A: reads preserved logs, never rewrites them.
        # CR-029: drop_active removes the junction correctly on Windows too.
        drop_active(active)
        make_active(active, code_a)
        self.assertEqual(version(), "3.1.0")
        status = run_active("status", run_id)
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(events.read_bytes(), bytes_after_b)
        doctor = json.loads(run_active("doctor", "--rebuild-index").stdout)
        self.assertIn(run_id, doctor["registered_runs"])
        self.assertEqual(events.read_bytes(), bytes_after_b, "post-rollback action rewrote logs")
        self.assertEqual(
            hashlib.sha256(events.read_bytes()[: len(bytes_after_a)]).hexdigest(), prefix_hash
        )
        # Isolation: no global writes, no dependency installation into HOME.
        self.assertEqual(list(self.home.rglob("*")), [])
        self.assertFalse((self.home / ".local").exists())


if __name__ == "__main__":
    unittest.main()
