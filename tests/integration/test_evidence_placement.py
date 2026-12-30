"""BA01/BA-T01 integration: evidence placement for Document/Build workspaces.

Covers: copy-only placement, prepared_hashes refresh (else _verify_prepared
fails at freeze), Build zero git-metadata writes, evidence excluded from
candidate snapshot, V1 run directory bytes unchanged, git ls-files evidence.
"""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from arena.config import default_config, select_workers
from arena.evidence.ingest import ingest_snapshot
from arena.evidence.workspace_evidence import place_evidence
from arena.workspaces import freeze_workspace, prepare_build_workspaces, prepare_document_workspaces


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


class DocumentEvidencePlacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "contract.md").write_text("# Contract\nPayment due within 30 days.\n")
        (self.source / "ledger.csv").write_text("date,amount\n2026-01,10\n2026-02,20\n")
        self.config = default_config()

    def tearDown(self):
        self.tmp.cleanup()

    def _prepare(self):
        return prepare_document_workspaces(self.root / "runs", self.source, self.config, "# Task\nReview.")

    def test_evidence_is_copied_not_linked_and_hashes_refreshed(self):
        workspaces = self._prepare()
        workspace = list(workspaces.values())[0]
        before = workspace.prepared_hashes
        self.assertNotIn("evidence/manifest-summary.json", before)
        run_dir = self.root / "runs" / "run-1"
        snapshot = ingest_snapshot(run_dir, [workspace.cwd / "input"])
        place_evidence(workspace, snapshot)
        placed = workspace.cwd / "evidence"
        self.assertTrue((placed / "manifest-summary.json").is_file())
        self.assertTrue((placed / "anchors.json").is_file())
        self.assertTrue((placed / "view").is_dir())
        self.assertFalse((placed / "manifest-summary.json").is_symlink())
        self.assertIn("evidence/manifest-summary.json", workspace.prepared_hashes)
        self.assertIn("EVIDENCE.md", workspace.prepared_hashes)
        self.assertEqual(workspace.prepared_hashes["EVIDENCE.md"], _sha(workspace.cwd / "EVIDENCE.md"))
        frozen = freeze_workspace(workspace)
        self.assertFalse(any(p.startswith("evidence") for p in frozen.frozen_hashes))

    def test_task_and_input_bytes_unchanged_by_placement(self):
        workspaces = self._prepare()
        workspace = list(workspaces.values())[0]
        task_before = (workspace.cwd / "TASK.md").read_bytes()
        input_before = (workspace.cwd / "input/contract.md").read_bytes()
        run_dir = self.root / "runs" / "run-1"
        snapshot = ingest_snapshot(run_dir, [workspace.cwd / "input"])
        place_evidence(workspace, snapshot)
        self.assertEqual((workspace.cwd / "TASK.md").read_bytes(), task_before)
        self.assertEqual((workspace.cwd / "input/contract.md").read_bytes(), input_before)


def _git_metadata_hash(repo: Path) -> str:
    import hashlib
    import json

    entries = []
    for path in sorted((repo / ".git").rglob("*")):
        if path.is_file():
            entries.append((path.relative_to(repo / ".git").as_posix(), hashlib.sha256(path.read_bytes()).hexdigest()))
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()


def _sha(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


class BuildEvidencePlacementTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Arena")
        git(self.repo, "config", "user.email", "arena@example.com")
        (self.repo / "invoice.py").write_text("def total(rows):\n    return sum(rows)\n")
        git(self.repo, "add", "invoice.py")
        git(self.repo, "commit", "-qm", "init")
        self.config = default_config()

    def tearDown(self):
        self.tmp.cleanup()

    def test_evidence_lands_in_worktree_without_git_writes(self):
        workspaces = prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")
        workspace = next(iter(workspaces.values()))
        run_dir = self.root / "runs" / "run-1"
        snapshot = ingest_snapshot(run_dir, [workspace.cwd])
        repo_git_before = _git_metadata_hash(self.repo)
        place_evidence(workspace, snapshot)
        placed = workspace.cwd / "evidence"
        self.assertTrue((placed / "manifest-summary.json").is_file())
        self.assertTrue((workspace.cwd / "EVIDENCE.md").is_file())
        self.assertEqual(
            repo_git_before,
            _git_metadata_hash(self.repo),
            "placement must not touch any git metadata (worktrees live under .git/worktrees)",
        )
        self.assertEqual(git(workspace.cwd, "ls-files", "evidence/"), "", "evidence must stay untracked")
        frozen = freeze_workspace(workspace)
        self.assertFalse(any(p == "evidence" or p.startswith("evidence/") for p in frozen.frozen_hashes))
        self.assertNotIn("EVIDENCE.md", frozen.frozen_hashes)
        self.assertFalse(
            any(p == "evidence" or p.startswith("evidence/") or p == "EVIDENCE.md" for p in frozen.untracked_files)
        )

    def test_multi_worker_build_ingest_ignores_linked_worktree_git_files(self):
        workspaces = prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")
        roots = [workspace.cwd for workspace in workspaces.values()]
        self.assertEqual(len(roots), len(select_workers(default_config())))
        for root in roots:
            self.assertTrue((root / ".git").is_file(), "linked worktrees use a .git file")
        snapshot = ingest_snapshot(self.root / "runs" / "run-1", roots)
        paths = [f["relative_path"] for f in snapshot.manifest["files"]]
        self.assertIn("invoice.py", paths)
        self.assertNotIn(".git", paths)

    def test_runner_owned_evidence_paths_collision_detected(self):
        (self.repo / "EVIDENCE.md").write_text("tracked\ne")
        git(self.repo, "add", "EVIDENCE.md")
        git(self.repo, "commit", "-qm", "tracked evidence")
        with self.assertRaises(Exception):
            prepare_build_workspaces(self.root / "runs", self.repo, self.config, "# Task")


if __name__ == "__main__":
    unittest.main()
