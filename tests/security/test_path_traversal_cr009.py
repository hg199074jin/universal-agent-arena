"""CR-009 security regressions: unvalidated path segments must never escape.

Traversal run ids, malicious comparison spec ids and Windows drive-qualified
evidence paths are all refused before any path is built.

Run: PYTHONPATH=scripts python3 -m unittest tests.security.test_path_traversal_cr009 -v
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.benchmark import comparison
from arena.judge_packet import verify_evidence
from arena.runtime import recovery
from arena.runtime.events import EventStreamError
from arena.runner import RunRecoveryError, load_run
from arena.storage.catalog import RegistrationError


ARENA_CLI = Path(__file__).resolve().parents[2] / "scripts" / "arena.py"


class TraversalRunIdTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        (self.root / "runs").mkdir(parents=True)
        self.secret = self.root / "secret.txt"
        self.secret.write_text("TOP SECRET\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_recover_run_refuses_traversal(self):
        for bad in ("../..", "run/../../secret.txt", "..", "a/b"):
            with self.subTest(bad=bad):
                with self.assertRaises((RegistrationError, EventStreamError)):
                    recovery.recover_run(self.root / "runs", bad)

    def test_load_run_refuses_traversal(self):
        for bad in ("../../secret.txt", "..", "run/../secret"):
            with self.subTest(bad=bad):
                with self.assertRaises((RunRecoveryError, RegistrationError)):
                    load_run(self.root, bad)

    def test_cli_escalate_refuses_traversal_run_id(self):
        proc = subprocess.run(
            [sys.executable, str(ARENA_CLI), "escalate", "../../secret",
             "--trigger", "major_dispute", "--reason", "x", "--root", str(self.root)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid run_id", proc.stdout)
        self.assertFalse((self.root / "secret").exists())

    def test_cli_decision_refuses_traversal_run_id(self):
        proc = subprocess.run(
            [sys.executable, str(ARENA_CLI), "decision", "../../secret",
             "--claim", "c1", "--decision-type", "accept", "--reason", "x",
             "--root", str(self.root)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid run_id", proc.stdout)

    def test_cli_verify_refuses_traversal_run_id(self):
        proc = subprocess.run(
            [sys.executable, str(ARENA_CLI), "verify", "../../secret.txt",
             "--slot", "A", "--finding", "F1", "--root", str(self.root)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid run_id", proc.stdout)

    def test_cli_reveal_refuses_traversal_run_id(self):
        proc = subprocess.run(
            [sys.executable, str(ARENA_CLI), "reveal", "../../secret.txt",
             "--root", str(self.root)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertNotEqual(proc.returncode, 0)
        self.assertNotIn("TOP SECRET", proc.stdout + proc.stderr)

    def test_cli_apply_refuses_traversal_run_id(self):
        proc = subprocess.run(
            [sys.executable, str(ARENA_CLI), "apply", "../../evil",
             "--repo", str(self.root), "--mode", "verify", "--root", str(self.root)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("invalid run_id", proc.stdout)

    def test_cli_doctor_recover_run_refuses_traversal(self):
        proc = subprocess.run(
            [sys.executable, str(ARENA_CLI), "doctor", "--recover-run", "../../secret.txt",
             "--root", str(self.root)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertNotIn("TOP SECRET", proc.stdout + proc.stderr)


class ComparisonSpecIdTests(unittest.TestCase):
    """CR-009: arm names, worker ids and comparison_id become path segments."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.base = Path(self.tmp.name)
        (self.base / "source").mkdir()
        (self.base / "source" / "input.md").write_text("input\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _spec_data(self, **overrides):
        data = {
            "synthetic": True,
            "task": {"text": "compare"},
            "source": str(self.base / "source"),
            "case": {"case_id": "case-1", "version": "1", "oracle_version": "1"},
            "oracle": [{"point_id": "O1", "claim": "claim"}],
            "arms": [
                {"name": "direct", "kind": "v3-direct", "workers": ["w1"]},
                {"name": "baseline", "kind": "v1", "workers": ["v1a"]},
                {"name": "hybrid", "kind": "v3-hybrid", "workers": ["w2"]},
            ],
        }
        data.update(overrides)
        return data

    def test_malicious_arm_name_is_refused(self):
        data = self._spec_data()
        data["arms"][0]["name"] = "../../evil"
        with self.assertRaises(comparison.ComparisonError):
            comparison.spec_from_dict(data, base_dir=self.base, allow_real=False)

    def test_malicious_worker_name_is_refused(self):
        data = self._spec_data()
        data["arms"][0]["workers"] = ["../../evil"]
        with self.assertRaises(comparison.ComparisonError):
            comparison.spec_from_dict(data, base_dir=self.base, allow_real=False)

    def test_malicious_comparison_id_is_refused(self):
        data = self._spec_data(comparison_id="../../evil")
        with self.assertRaises(comparison.ComparisonError):
            comparison.spec_from_dict(data, base_dir=self.base, allow_real=False)

    def test_dotdot_arm_name_is_refused_even_inside_charset(self):
        data = self._spec_data()
        data["arms"][0]["name"] = ".."
        with self.assertRaises(comparison.ComparisonError):
            comparison.spec_from_dict(data, base_dir=self.base, allow_real=False)

    def test_valid_ids_still_parse(self):
        data = self._spec_data(comparison_id="cmp-fine.1")
        data["arms"][0]["statements"] = {"w1": ["statement one"]}
        data["arms"][1]["statements"] = {"v1a": ["baseline statement"]}
        data["arms"][2]["statements"] = {"w2": ["hybrid statement"]}
        spec = comparison.spec_from_dict(data, base_dir=self.base, allow_real=False)
        self.assertEqual(spec.comparison_id, "cmp-fine.1")


class WindowsEvidencePathTests(unittest.TestCase):
    """CR-009: Build evidence refs must reject Windows-style escape paths."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        run_dir = self.root / "runs" / "run-ev"
        (run_dir / "workers" / "worker-a" / "snapshot" / "src").mkdir(parents=True)
        (run_dir / "workers" / "worker-a" / "snapshot" / "src" / "code.py").write_text(
            "x = 1\n", encoding="utf-8"
        )
        (run_dir / "workers" / "worker-a" / "result.json").write_text(json.dumps({
            "findings": [],
        }), encoding="utf-8")
        (run_dir / "progress-map.json").write_text(json.dumps({"A": "worker-a"}), encoding="utf-8")
        (run_dir / "blind-map.json").write_text(json.dumps({"A": "worker-a"}), encoding="utf-8")
        (run_dir / "manifest.json").write_text(json.dumps({
            "run_id": "run-ev",
            "run_state": "JUDGING",
            "workspace_type": "Build",
            "input_manifest": {"files": {}, "head": "", "clean": True, "status": ""},
        }), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _finding_run(self, relative_path: str) -> None:
        result_path = self.root / "runs" / "run-ev" / "workers" / "worker-a" / "result.json"
        result_path.write_text(json.dumps({
            "findings": [{
                "finding_id": "F1",
                "statement": "s",
                "evidence_refs": [{
                    "relative_path": relative_path,
                    "locator": "line 1",
                    "excerpt_or_value": "x = 1",
                }],
            }],
        }), encoding="utf-8")

    def _verify(self, relative_path: str):
        self._finding_run(relative_path)
        return verify_evidence(self.root, "run-ev", "A", "F1")

    def test_windows_drive_path_is_rejected(self):
        report = self._verify("C:/Windows/system32/config")
        check = report["checks"][0]
        self.assertEqual(check["status"], "rejected")
        self.assertEqual(check["reason"], "path_not_relative")

    def test_backslash_relative_is_rejected(self):
        report = self._verify("src\\code.py")
        check = report["checks"][0]
        self.assertEqual(check["status"], "rejected")
        self.assertEqual(check["reason"], "path_not_relative")

    def test_unc_path_is_rejected(self):
        report = self._verify("\\\\host\\share\\x.py")
        check = report["checks"][0]
        self.assertEqual(check["status"], "rejected")

    def test_valid_relative_evidence_still_verifies(self):
        report = self._verify("src/code.py")
        check = report["checks"][0]
        self.assertEqual(check["status"], "verified")


if __name__ == "__main__":
    unittest.main()
