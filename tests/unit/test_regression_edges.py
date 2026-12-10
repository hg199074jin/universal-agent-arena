import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from arena.config import default_config
from arena.judge_packet import JudgePacketError, build_judge_packet, verify_evidence
from arena.manifest import create_run
from arena.process import cancel_process
from arena.results import finalize_results, parse_worker_result
from arena.workspaces import (
    IntegrityError,
    freeze_workspace,
    prepare_build_workspaces,
    prepare_document_workspaces,
)


def valid_result():
    return {
        "schema_version": "1.0",
        "summary": "supported",
        "findings": [],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }


class RegressionEdgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_cow_failure_falls_back_to_independent_copy(self):
        source = self.root / "source"
        source.mkdir()
        (source / "a.md").write_text("a")
        real_run = subprocess.run

        def fake_run(argv, *args, **kwargs):
            if argv and argv[0] == "cp":
                raise subprocess.CalledProcessError(1, argv)
            return real_run(argv, *args, **kwargs)

        with patch("arena.workspaces.subprocess.run", side_effect=fake_run):
            workspaces = prepare_document_workspaces(self.root / "runs", source, default_config(), "# Task")
        copied = workspaces["claude"].cwd / "input/a.md"
        self.assertEqual(copied.read_text(), "a")
        self.assertNotEqual(copied.stat().st_ino, (source / "a.md").stat().st_ino)

    def test_input_byte_limit_is_enforced(self):
        source = self.root / "source"
        source.mkdir()
        (source / "a.md").write_text("x" * 100)
        config = default_config()
        config.input_max_bytes = 10
        with self.assertRaises(IntegrityError):
            prepare_document_workspaces(self.root / "runs", source, config, "# Task")

    def test_frozen_snapshot_tampering_is_detected(self):
        source = self.root / "source"
        source.mkdir()
        (source / "a.md").write_text("a")
        workspaces = prepare_document_workspaces(self.root / "runs", source, default_config(), "# Task")
        workspace = workspaces["claude"]
        (workspace.cwd / "output/result.json").write_text("{}")
        freeze_workspace(workspace)
        (workspace.snapshot_dir / "result.json").write_text("tampered")
        with self.assertRaises(IntegrityError):
            freeze_workspace(workspace)

    def test_sensitive_untracked_build_file_is_rejected(self):
        repo = self.root / "repo"
        repo.mkdir()
        subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
        (repo / "README.md").write_text("base")
        subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True)
        subprocess.run(["git", "-C", str(repo), "commit", "-m", "base"], check=True, capture_output=True)
        workspaces = prepare_build_workspaces(self.root / "runs", repo, default_config(), "# Task")
        (workspaces["claude"].cwd / ".env").write_text("SECRET=do-not-package")
        with self.assertRaises(IntegrityError):
            freeze_workspace(workspaces["claude"])

    def test_worker_scoped_integrity_event_does_not_veto_other_workers(self):
        run = create_run(self.root, task_sha256="d" * 64, workspace_type="Document")
        snapshot = run.run_dir / "workers/claude/snapshot"
        snapshot.mkdir(parents=True)
        (snapshot / "result.json").write_text(json.dumps(valid_result()))
        run.manifest["workers"]["claude"]["status"] = "SUCCESS"
        # v3 eligibility also requires cleanup verification; set it so these
        # tests exercise their actual intent (integrity scope / BOM parsing),
        # not the unrelated cleanup gate.
        run.manifest["workers"]["claude"]["cleanup_verified"] = True
        run.manifest["integrity_events"] = [{"worker": "codex", "type": "FREEZE_FAILED", "detail": "denied"}]
        run.save_manifest()
        finalize_results(run, Path.cwd())
        self.assertTrue(run.manifest["workers"]["claude"]["eligible"])

    def test_run_scoped_integrity_event_still_vetoes_every_worker(self):
        run = create_run(self.root, task_sha256="e" * 64, workspace_type="Document")
        snapshot = run.run_dir / "workers/claude/snapshot"
        snapshot.mkdir(parents=True)
        (snapshot / "result.json").write_text(json.dumps(valid_result()))
        run.manifest["workers"]["claude"]["status"] = "SUCCESS"
        # v3 eligibility also requires cleanup verification; set it so these
        # tests exercise their actual intent (integrity scope / BOM parsing),
        # not the unrelated cleanup gate.
        run.manifest["workers"]["claude"]["cleanup_verified"] = True
        run.manifest["integrity_events"] = [{"type": "RUNNER_INTERRUPTED", "detail": "gone"}]
        run.save_manifest()
        finalize_results(run, Path.cwd())
        self.assertFalse(run.manifest["workers"]["claude"]["eligible"])

    def test_utf8_bom_result_file_is_accepted(self):
        # Windows PowerShell's Set-Content writes UTF-8 with BOM; a JSON worker
        # result must still parse on any platform.
        run = create_run(self.root, task_sha256="f" * 64, workspace_type="Document")
        snapshot = run.run_dir / "workers/claude/snapshot"
        snapshot.mkdir(parents=True)
        (snapshot / "result.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(valid_result()).encode("utf-8"))
        run.manifest["workers"]["claude"]["status"] = "SUCCESS"
        # v3 eligibility also requires cleanup verification; set it so these
        # tests exercise their actual intent (integrity scope / BOM parsing),
        # not the unrelated cleanup gate.
        run.manifest["workers"]["claude"]["cleanup_verified"] = True
        run.save_manifest()
        finalize_results(run, Path.cwd())
        worker = run.manifest["workers"]["claude"]
        self.assertTrue(worker["schema_valid"])
        self.assertTrue(worker["eligible"])

    def test_failed_process_with_valid_json_is_not_eligible(self):
        run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        snapshot = run.run_dir / "workers/claude/snapshot"
        snapshot.mkdir(parents=True)
        (snapshot / "result.json").write_text(json.dumps(valid_result()))
        run.manifest["workers"]["claude"]["status"] = "FAILED"
        run.save_manifest()
        finalize_results(run, Path.cwd())
        self.assertFalse(run.manifest["workers"]["claude"]["eligible"])

    def test_multiple_final_json_candidates_are_not_accepted(self):
        run = create_run(self.root, task_sha256="b" * 64, workspace_type="Document")
        snapshot = run.run_dir / "workers/claude/snapshot"
        snapshot.mkdir(parents=True)
        first = json.dumps(valid_result())
        second = json.dumps({**valid_result(), "summary": "other"})
        parsed = parse_worker_result(run, "claude", Path("schemas/worker-result.schema.json"), first + "\n```json\n" + second + "\n```")
        self.assertFalse(parsed.schema_valid)
        self.assertIn("multiple_json_candidates", parsed.errors)

    def test_cancel_rejects_pid_identity_mismatch(self):
        self.assertFalse(cancel_process(os.getpid(), "not-the-real-start-token"))

    def test_missing_evidence_file_is_unresolved(self):
        run = create_run(self.root, task_sha256="c" * 64, workspace_type="Document")
        (run.run_dir / "task.md").write_text("# Task")
        run.manifest["source_root"] = str(self.root / "missing-source")
        snapshot = run.run_dir / "workers/claude/snapshot"
        snapshot.mkdir(parents=True)
        result = valid_result()
        result["findings"] = [{
            "finding_id": "F-1",
            "statement": "claim",
            "kind": "fact",
            "evidence_refs": [{"relative_path": "input/missing.md", "locator": "line 1", "excerpt_or_value": "x"}],
            "reasoning": "r",
            "counter_evidence": [],
            "limitations": [],
            "severity": "info",
            "confidence": 0.5,
            "follow_up": "f",
        }]
        (snapshot / "result.json").write_text(json.dumps(result))
        run.manifest["source_root"] = str(self.root / "missing-source")
        run.manifest["input_manifest"] = {"files": {"missing.md": {"sha256": "0" * 64}}}
        run.manifest["workers"]["claude"]["eligible"] = True
        run.save_manifest()
        build_judge_packet(run, self.root)
        blind_map = json.loads((run.run_dir / "blind-map.json").read_text())
        slot = next(slot for slot, worker in blind_map.items() if worker == "claude")
        verification = verify_evidence(self.root, run.manifest["run_id"], slot, "F-1")
        self.assertEqual(verification["status"], "unresolved")


if __name__ == "__main__":
    unittest.main()
