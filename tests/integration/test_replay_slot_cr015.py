"""CR-015: replay_slot prepares ONE workspace, re-injects frozen pack/ and
evidence/, cleans up refused replays and never finalizes behind a live
sibling worker.

The old replay prepared workspaces with the FULL multi-agent config: one
workspace per enabled agent was created and every unused one leaked under the
attempt directory; pack/ and evidence/ were missing from the replay workspace;
a baseline mismatch leaked the freshly created workspace; and a replay
finalized the run (premature quorum, AWAITING_JUDGE) while a sibling attempt
was still running.
"""
import glob
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import arena.runner as runner_module
from arena.config import AgentConfig, default_config
from arena.runner import SlotError, cancel_run, load_run, replay_slot, start_run


ROOT = Path(__file__).resolve().parents[2]
FAKE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
TOGGLE_AGENT = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent_toggle.py"


class ReplayWorkspaceIsolationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "input.md").write_text("synthetic input\n")
        self.task = self.root / "TASK.md"
        self.task.write_text("# Task\nReturn the required JSON.\n")
        self.config = default_config()
        self.config.agents = {
            "claude": AgentConfig(command=str(FAKE_AGENT), enabled=True),
            "codex": AgentConfig(command=str(TOGGLE_AGENT), enabled=True),
        }
        self.config.max_concurrency = 2

    def tearDown(self):
        for key in ("FAKE_TOGGLE", "FAKE_CLAUDE_SLEEP_SECONDS", "FAKE_MODE"):
            os.environ.pop(key, None)
        self.tmp.cleanup()

    def slot_of(self, run_id, worker_id):
        run = load_run(self.root, run_id)
        return next(slot for slot, worker in run.slot_to_worker.items() if worker == worker_id)

    def _start_run_with_failed_codex_and_running_claude(self):
        """codex fails fast; claude keeps the run RUNNING (replay is allowed)."""
        os.environ["FAKE_TOGGLE"] = "fail"
        os.environ["FAKE_CLAUDE_SLEEP_SECONDS"] = "30"
        run_id = start_run(self.root, self.task, self.source, config=self.config, workspace_type="Document")
        slot = self.slot_of(run_id, "codex")
        deadline = time.time() + 15
        while time.time() < deadline:
            run = load_run(self.root, run_id)
            worker = run.manifest["workers"]["codex"]
            if worker["status"] in {"SUCCESS", "FAILED"} and "reason" in worker:
                break
            time.sleep(0.1)
        os.environ.pop("FAKE_TOGGLE", None)
        os.environ.pop("FAKE_CLAUDE_SLEEP_SECONDS", None)
        return run_id, slot

    def _watched_replay(self, run_id, slot):
        """replay_slot with a spy recording the replay workspace preparation."""
        observed = {}
        original = runner_module.prepare_document_workspaces

        def wrapper(run_dir, source, config, task_text):
            observed["enabled"] = [
                name for name, agent in config.agents.items() if agent.enabled
            ]
            workspaces = original(run_dir, source, config, task_text)
            observed["workspaces"] = list(workspaces)
            observed["cwd"] = Path(workspaces[observed["enabled"][0]].cwd)
            return workspaces

        with patch.object(runner_module, "prepare_document_workspaces", wrapper):
            result = replay_slot(self.root, run_id, slot)
        return result, observed

    def test_replay_prepares_exactly_one_workspace_and_reinjects_evidence(self):
        run_id, slot = self._start_run_with_failed_codex_and_running_claude()
        result, observed = self._watched_replay(run_id, slot)
        # CR-015.1: only the replayed agent is enabled — exactly ONE workspace
        # is prepared, not one per enabled agent of the run config.
        self.assertEqual(observed["enabled"], ["codex"])
        self.assertEqual(observed["workspaces"], ["codex"])
        self.assertEqual(result["attempt_no"], 2)
        replay_cwd = observed["cwd"]
        # CR-015.4: the frozen evidence/ tree and guide are re-injected.
        self.assertTrue((replay_cwd / "evidence" / "manifest-summary.json").is_file())
        self.assertTrue((replay_cwd / "evidence" / "anchors.json").is_file())
        self.assertTrue((replay_cwd / "EVIDENCE.md").is_file())
        cancel_run(self.root, run_id)

    def test_replay_reinjects_frozen_pack_from_original_workspace(self):
        run_id, slot = self._start_run_with_failed_codex_and_running_claude()
        run = load_run(self.root, run_id)
        runtime = json.loads((run.run_dir / "worker-runtime.json").read_text(encoding="utf-8"))
        original_cwd = next(
            entry["cwd"] for entry in runtime["workers"] if entry["worker_id"] == "codex"
        )
        # The pack registry no longer has this pack; the frozen copy inside the
        # original workspace is the fallback source (CR-015.4).
        pack_dir = Path(original_cwd) / "pack"
        pack_dir.mkdir(parents=True, exist_ok=True)
        (pack_dir / "RUBRIC.md").write_text("# Rubric\n\nfrozen rubric\n", encoding="utf-8")
        run.manifest["pack"] = {"pack_id": "gone-pack", "version": "9.9.9"}
        run.save_manifest()

        result, observed = self._watched_replay(run_id, slot)
        self.assertEqual(result["attempt_no"], 2)
        replay_cwd = observed["cwd"]
        self.assertEqual(
            (replay_cwd / "pack" / "RUBRIC.md").read_text(encoding="utf-8"),
            "# Rubric\n\nfrozen rubric\n",
        )
        cancel_run(self.root, run_id)

    def test_baseline_mismatch_cleans_up_replay_workspace(self):
        run_id, slot = self._start_run_with_failed_codex_and_running_claude()
        # First replay succeeds (attempt 2), the run stays RUNNING.
        first, _ = self._watched_replay(run_id, slot)
        self.assertEqual(first["attempt_no"], 2)
        tempdir = Path(tempfile.gettempdir())
        arena_dirs_before = set(glob.glob(str(tempdir / "arena-*")))
        # Mutate the frozen input: the SECOND replay must be refused on the
        # baseline check and remove the workspace it just created.
        (self.source / "input.md").write_text("mutated input\n", encoding="utf-8")
        attempts_before = {
            path.name for path in (self.root / "runs" / run_id / "attempts").iterdir()
        }
        with self.assertRaisesRegex(SlotError, "baseline changed"):
            replay_slot(self.root, run_id, slot)
        attempts_after = {
            path.name for path in (self.root / "runs" / run_id / "attempts").iterdir()
        }
        self.assertEqual(attempts_after, attempts_before)
        # No leaked workspace tempdirs from the refused replay.
        self.assertEqual(
            set(glob.glob(str(tempdir / "arena-*"))) - arena_dirs_before,
            set(),
            "refused replay leaked a workspace tempdir",
        )
        cancel_run(self.root, run_id)

    def test_replay_does_not_finalize_behind_running_sibling(self):
        run_id, slot = self._start_run_with_failed_codex_and_running_claude()
        result = replay_slot(self.root, run_id, slot)
        self.assertTrue(result.get("finalize_deferred"))
        self.assertIsNone(result["quorum"])
        run = load_run(self.root, run_id)
        # The run stays open for the still-running sibling; no judge packet.
        self.assertEqual(run.manifest["run_state"], "RUNNING")
        self.assertFalse((run.run_dir / "judge" / "packet").exists())
        cancel_run(self.root, run_id)


if __name__ == "__main__":
    unittest.main()
