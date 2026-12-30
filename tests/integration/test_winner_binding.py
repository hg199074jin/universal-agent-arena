"""S14 / F-R16: a frozen Build winner must produce a REAL apply binding.

The Web plan endpoint reads ``run/apply/winner-binding.json``. Before this fix
nothing in the codebase wrote that file: ``grep -rn "winner-binding" scripts/``
matched only the reader in ``web/app.py``. So the only way to get a Web plan was
to hand-write the binding — exactly the fake fixture S14 forbids ("不能手工
fixture 写文件充当 E2E"). A Build run could freeze a winner and still be unable
to produce a plan, and the refusal message blamed the operator's run.

The producer must join what the run already knows at freeze time:
  - the frozen winner: ``judge/scorecard.json`` winner_slot -> worker via
    ``blind-map.json``;
  - that worker's real diff: ``workers/<worker>/diff.patch`` written by
    ``workspaces.freeze_workspace``;
  - the repo's base HEAD the candidates were cut from.

Nothing may be invented: no diff, no changed files, or a winner whose diff is
absent must produce an honest "no_changes"/refusal, never an empty fake plan.
"""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from arena.delivery.build_apply import plan_apply
import os


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


class WinnerBindingProducerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Arena")
        git(self.repo, "config", "user.email", "arena@example.com")
        (self.repo / "module.py").write_text("VALUE = 1\n", newline="\n")
        git(self.repo, "add", "module.py")
        git(self.repo, "commit", "-qm", "init")
        self.base_head = git(self.repo, "rev-parse", "HEAD")
        self.run_dir = self.root / "runs" / "run-build"
        self.run_dir.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _freeze_artifacts(self, *, slot_to_worker, winner_slot, diffs, frozen_contents=None):
        frozen_contents = frozen_contents or {}
        """Lay down exactly the artifacts the runner/freeze already produce.

        ``worker-runtime.json`` is what the runner writes before launching the
        candidates; it carries the source head each candidate was cut from.
        """
        (self.run_dir / "judge").mkdir(parents=True)
        (self.run_dir / "judge" / "scorecard.json").write_text(
            json.dumps({"winner_slot": winner_slot, "accuracy": 90}), newline="\n")
        (self.run_dir / "blind-map.json").write_text(json.dumps(slot_to_worker), newline="\n")
        (self.run_dir / "manifest.json").write_text(
            json.dumps({"workspace_type": "Build", "input_path": str(self.repo), "source_root": str(self.repo)}), newline="\n")
        runtime = {"workers": []}
        for worker, diff in diffs.items():
            worker_dir = self.run_dir / "workers" / worker
            worker_dir.mkdir(parents=True, exist_ok=True)
            (worker_dir / "diff.patch").write_text(diff, newline="\n")
            # The frozen candidate tree: apply_plan writes full file content,
            # so the binding reads the post-change content from here.
            snapshot = worker_dir / "snapshot"
            snapshot.mkdir(parents=True, exist_ok=True)
            for relative in frozen_contents.get(worker, {}):
                target = snapshot / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(frozen_contents[worker][relative], newline="\n")
            runtime["workers"].append(
                {"worker_id": worker, "source_head": self.base_head, "workspace_type": "Build"}
            )
        (self.run_dir / "worker-runtime.json").write_text(json.dumps(runtime), newline="\n")

    def _produce(self):
        from arena.delivery.winner_binding import produce_winner_binding

        return produce_winner_binding(self.run_dir)

    def test_a_frozen_build_winner_writes_a_real_binding(self):
        """The winning slot's actual diff becomes the binding's patches."""
        diff = (
            "diff --git a/module.py b/module.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/module.py\n"
            "+++ b/module.py\n"
            "@@ -1 +1 @@\n"
            "-VALUE = 1\n"
            "+VALUE = 2\n"
        )
        self._freeze_artifacts(
            slot_to_worker={"A": "claude", "B": "codex"},
            winner_slot="A",
            diffs={"claude": diff, "codex": "diff --git a/other.py b/other.py\n"},
            frozen_contents={"claude": {"module.py": "VALUE = 2\n"}},
        )

        binding = self._produce()

        self.assertEqual(binding["winning_slot"], "A")
        self.assertEqual(binding["winning_worker"], "claude")
        self.assertEqual(binding["base_head"], self.base_head)
        self.assertEqual(binding["files"], ["module.py"])
        # apply_plan writes this verbatim, so it must be FILE CONTENT, not a diff.
        self.assertEqual(binding["patches"]["module.py"], "VALUE = 2\n")
        self.assertFalse(binding.get("no_changes"))
        # The binding must be usable: a real plan can be built from it.
        plan = plan_apply(
            self.repo,
            files=binding["files"],
            patches=binding["patches"],
            expected_head=binding["base_head"],
        )
        self.assertTrue(plan["plan_hash"])

    def test_the_losing_slots_diff_is_not_in_the_binding(self):
        """Only the winner's work may be applied — a loser's file must not leak."""
        winner_diff = (
            "diff --git a/module.py b/module.py\n"
            "--- a/module.py\n"
            "+++ b/module.py\n"
            "@@ -1 +1 @@\n"
            "-VALUE = 1\n"
            "+VALUE = 2\n"
        )
        loser_diff = (
            "diff --git a/loser.py b/loser.py\n"
            "new file mode 100644\n"
            "--- /dev/null\n"
            "+++ b/loser.py\n"
            "@@ -0,0 +1 @@\n"
            "+LOSER = True\n"
        )
        self._freeze_artifacts(
            slot_to_worker={"A": "claude", "B": "codex"},
            winner_slot="A",
            diffs={"claude": winner_diff, "codex": loser_diff},
            frozen_contents={
                "claude": {"module.py": "VALUE = 2\n"},
                "codex": {"loser.py": "LOSER = True\n"},
            },
        )

        binding = self._produce()

        self.assertNotIn("loser.py", binding["files"])
        self.assertNotIn("loser.py", binding["patches"])

    def test_a_winner_with_an_empty_diff_is_honestly_no_changes(self):
        self._freeze_artifacts(
            slot_to_worker={"A": "claude"}, winner_slot="A", diffs={"claude": ""},
            frozen_contents={"claude": {"module.py": "VALUE = 1\n"}},
        )

        binding = self._produce()

        self.assertTrue(binding["no_changes"])
        self.assertEqual(binding["files"], [])
        self.assertEqual(binding["patches"], {})

    def test_no_frozen_winner_produces_no_binding(self):
        """Without a frozen winner there is nothing to bind — never a guess."""
        self._freeze_artifacts(
            slot_to_worker={"A": "claude"}, winner_slot="Z", diffs={"claude": ""}
        )

        with self.assertRaises(Exception) as caught:
            self._produce()
        self.assertIn("winner", str(caught.exception).lower())

    def test_a_document_run_produces_no_build_binding(self):
        """Document runs have no repo diff; the binding must not fabricate one."""
        self._freeze_artifacts(
            slot_to_worker={"A": "claude"}, winner_slot="A", diffs={"claude": ""}
        )
        (self.run_dir / "manifest.json").write_text(
            json.dumps({"workspace_type": "Document", "input_path": str(self.repo)}), newline="\n")

        with self.assertRaises(Exception) as caught:
            self._produce()
        self.assertIn("build", str(caught.exception).lower())

    def test_a_winner_whose_diff_is_missing_is_refused(self):
        """A winner with no recorded diff cannot silently become "no changes"."""
        self._freeze_artifacts(
            slot_to_worker={"A": "claude"}, winner_slot="A", diffs={}
        )

        with self.assertRaises(Exception) as caught:
            self._produce()
        self.assertIn("diff", str(caught.exception).lower())


if __name__ == "__main__":
    unittest.main()


class FreezeProducesBindingTests(unittest.TestCase):
    """S14: the binding must appear through the REAL freeze path, not by hand.

    ``freeze_verdict`` is what ``arena.py freeze-verdict`` calls. If the binding
    is only produced by a helper nobody calls, the Web plan is still impossible
    in practice — which was the original F-R16 defect.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Arena")
        git(self.repo, "config", "user.email", "arena@example.com")
        (self.repo / "module.py").write_text("VALUE = 1\n", newline="\n")
        git(self.repo, "add", "module.py")
        git(self.repo, "commit", "-qm", "init")
        self.head = git(self.repo, "rev-parse", "HEAD")

        from arena.manifest import create_run
        from arena.runtime.lifecycle import transition_run

        self.run = create_run(self.root, task_sha256="c" * 64, workspace_type="Build")
        for state in ("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
                      "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(self.run, state)
        self.run.manifest["strategy"] = "race"
        self.run.manifest["source_root"] = str(self.repo)
        for worker_id in ("claude", "codex"):
            self.run.manifest["workers"][worker_id]["status"] = "SUCCESS"
            self.run.manifest["workers"][worker_id]["eligible"] = True
        self.run.save_manifest()

        run_dir = self.run.run_dir
        (run_dir / "judge").mkdir(parents=True, exist_ok=True)
        (run_dir / "judge" / "packet").mkdir(parents=True, exist_ok=True)
        (run_dir / "judge" / "packet-hash.json").write_text(json.dumps({"packet_hash": "p" * 32}), newline="\n")
        (run_dir / "blind-map.json").write_text(json.dumps({"A": "claude", "B": "codex"}), newline="\n")
        (run_dir / "worker-runtime.json").write_text(json.dumps({"workers": [
            {"worker_id": "claude", "source_head": self.head, "workspace_type": "Build"},
            {"worker_id": "codex", "source_head": self.head, "workspace_type": "Build"},
        ]}), newline="\n")
        winner_diff = (
            "diff --git a/module.py b/module.py\n"
            "--- a/module.py\n"
            "+++ b/module.py\n"
            "@@ -1 +1 @@\n"
            "-VALUE = 1\n"
            "+VALUE = 2\n"
        )
        for worker_id, diff in (("claude", winner_diff), ("codex", "")):
            worker = run_dir / "workers" / worker_id
            worker.mkdir(parents=True, exist_ok=True)
            (worker / "diff.patch").write_text(diff, newline="\n")
        # The winner's frozen candidate tree: apply writes this content verbatim.
        frozen = run_dir / "workers" / "claude" / "snapshot"
        frozen.mkdir(parents=True, exist_ok=True)
        (frozen / "module.py").write_text("VALUE = 2\n", newline="\n")

    def tearDown(self):
        self.tmp.cleanup()

    def test_freezing_a_build_winner_writes_a_usable_binding(self):
        from arena.judge_packet import freeze_verdict

        freeze_verdict(self.run, "# Verdict\nA wins.\n", {"winner_slot": "A", "accuracy": 92})

        binding_path = self.run.run_dir / "apply" / "winner-binding.json"
        self.assertTrue(binding_path.exists(), "freeze did not produce the apply binding")
        binding = json.loads(binding_path.read_text())
        self.assertEqual(binding["winning_slot"], "A")
        self.assertEqual(binding["winning_worker"], "claude")
        self.assertEqual(binding["base_head"], self.head)
        self.assertEqual(binding["files"], ["module.py"])

        # And the Web plan path can now build a real plan from it.
        plan = plan_apply(
            self.repo,
            files=binding["files"],
            patches=binding["patches"],
            expected_head=binding["base_head"],
        )
        self.assertTrue(plan["plan_hash"])

    def test_the_freeze_event_reports_the_binding(self):
        from arena.judge_packet import freeze_verdict

        freeze_verdict(self.run, "# Verdict\nA wins.\n", {"winner_slot": "A", "accuracy": 92})

        events = [
            json.loads(line)
            for line in (self.run.run_dir / "events.jsonl").read_text().splitlines()
            if json.loads(line)["kind"] == "VERDICT_FROZEN"
        ]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["payload"]["apply_binding"]["status"], "written")
        self.assertEqual(events[0]["payload"]["apply_binding"]["winning_slot"], "A")

    def test_a_document_freeze_reports_not_applicable_not_an_error(self):
        from arena.judge_packet import freeze_verdict

        self.run.manifest["workspace_type"] = "Document"
        self.run.save_manifest()
        freeze_verdict(self.run, "# Verdict\nA wins.\n", {"winner_slot": "A"})

        events = [
            json.loads(line)
            for line in (self.run.run_dir / "events.jsonl").read_text().splitlines()
            if json.loads(line)["kind"] == "VERDICT_FROZEN"
        ]
        self.assertEqual(events[0]["payload"]["apply_binding"]["status"], "not_applicable")
        self.assertFalse((self.run.run_dir / "apply" / "winner-binding.json").exists())

    def test_a_build_freeze_whose_diff_is_missing_still_freezes_but_says_so(self):
        """The verdict is the reviewed outcome; a missing diff must not erase it."""
        from arena.judge_packet import freeze_verdict

        (self.run.run_dir / "workers" / "claude" / "diff.patch").unlink()
        freeze_verdict(self.run, "# Verdict\nA wins.\n", {"winner_slot": "A"})

        events = [
            json.loads(line)
            for line in (self.run.run_dir / "events.jsonl").read_text().splitlines()
            if json.loads(line)["kind"] == "VERDICT_FROZEN"
        ]
        status = events[0]["payload"]["apply_binding"]
        self.assertEqual(status["status"], "unavailable")
        self.assertIn("diff", status["reason"].lower())
        self.assertFalse((self.run.run_dir / "apply" / "winner-binding.json").exists())


class FrozenBindingCliChainTests(unittest.TestCase):
    """S14 end-to-end: frozen Build winner -> CLI plan -> approve -> apply -> verify.

    The operator types no diff. The plan comes from the binding the freeze
    produced, and apply runs in an ISOLATED target clone (never the run's own
    source repo), which is what "独立临时目标" requires.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source_repo = self.root / "source-repo"
        self.source_repo.mkdir()
        git(self.source_repo, "init", "-q")
        git(self.source_repo, "config", "user.name", "Arena")
        git(self.source_repo, "config", "user.email", "arena@example.com")
        (self.source_repo / "module.py").write_text("VALUE = 1\n", newline="\n")
        git(self.source_repo, "add", "module.py")
        git(self.source_repo, "commit", "-qm", "init")
        self.head = git(self.source_repo, "rev-parse", "HEAD")

        from arena.manifest import create_run
        from arena.runtime.lifecycle import transition_run

        self.run = create_run(self.root, task_sha256="d" * 64, workspace_type="Build")
        for state in ("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
                      "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(self.run, state)
        self.run.manifest["strategy"] = "race"
        self.run.manifest["source_root"] = str(self.source_repo)
        for worker_id in ("claude", "codex"):
            self.run.manifest["workers"][worker_id]["status"] = "SUCCESS"
            self.run.manifest["workers"][worker_id]["eligible"] = True
        self.run.save_manifest()

        run_dir = self.run.run_dir
        (run_dir / "judge" / "packet").mkdir(parents=True, exist_ok=True)
        (run_dir / "judge" / "packet-hash.json").write_text(json.dumps({"packet_hash": "p" * 32}), newline="\n")
        (run_dir / "blind-map.json").write_text(json.dumps({"A": "claude", "B": "codex"}), newline="\n")
        (run_dir / "worker-runtime.json").write_text(json.dumps({"workers": [
            {"worker_id": "claude", "source_head": self.head, "workspace_type": "Build"},
            {"worker_id": "codex", "source_head": self.head, "workspace_type": "Build"},
        ]}), newline="\n")
        diff = (
            "diff --git a/module.py b/module.py\n"
            "--- a/module.py\n"
            "+++ b/module.py\n"
            "@@ -1 +1 @@\n"
            "-VALUE = 1\n"
            "+VALUE = 2\n"
        )
        for worker_id, content in (("claude", diff), ("codex", "")):
            worker = run_dir / "workers" / worker_id
            worker.mkdir(parents=True, exist_ok=True)
            (worker / "diff.patch").write_text(content, newline="\n")
        # The winner's frozen candidate tree (what apply writes verbatim).
        frozen = run_dir / "workers" / "claude" / "snapshot"
        frozen.mkdir(parents=True, exist_ok=True)
        (frozen / "module.py").write_text("VALUE = 2\n", newline="\n")

        from arena.judge_packet import freeze_verdict

        freeze_verdict(self.run, "# Verdict\nA wins.\n", {"winner_slot": "A", "accuracy": 95})
        from arena.runtime.lifecycle import transition_run as _transition

        _transition(self.run, "COMPLETED", reason="test_reveal")
        self.run.manifest["blind_state"] = "REVEALED"
        self.run.save_manifest()

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args):
        import subprocess
        import os
        import sys

        env = {
            "PYTHONPATH": str(Path(__file__).resolve().parents[2] / "scripts"),
            "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", "")),
        }
        return subprocess.run(
            [sys.executable,
             str(Path(__file__).resolve().parents[2] / "scripts" / "arena.py"), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=90,
        )

    def test_the_frozen_binding_drives_the_whole_cli_chain(self):
        # An isolated target: a fresh clone of the source repo, not the source.
        target = self.root / "isolated-target"
        subprocess.run(
            ["git", "clone", "-q", str(self.source_repo), str(target)],
            check=True, capture_output=True,
        )
        base = ["apply", self.run.manifest["run_id"], "--repo", str(target), "--root", str(self.root)]

        planned = self.cli(*base, "--mode", "plan")
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads((self.run.run_dir / "apply" / "plan.json").read_text())
        self.assertEqual(plan["files"], ["module.py"], "the plan did not come from the frozen binding")
        self.assertEqual(plan["binding_base_head"], self.head)

        self.assertEqual(self.cli(*base, "--mode", "approve", "--reason", "operator").returncode, 0)
        applied = self.cli(*base, "--mode", "apply")
        self.assertEqual(applied.returncode, 0, applied.stdout + applied.stderr)
        self.assertEqual((target / "module.py").read_text(), "VALUE = 2\n")
        # The SOURCE repo is untouched: apply happened in the isolated target.
        self.assertEqual((self.source_repo / "module.py").read_text(), "VALUE = 1\n")

        verified = self.cli(*base, "--mode", "verify")
        self.assertEqual(verified.returncode, 0, verified.stdout)
        self.assertTrue(json.loads(verified.stdout)["verified"])

    def test_a_hand_typed_plan_still_works(self):
        """The operator-authored path must not be broken by the binding path."""
        base = ["apply", self.run.manifest["run_id"], "--repo", str(self.source_repo), "--root", str(self.root)]
        planned = self.cli(*base, "--mode", "plan", "--operator-plan", "--files", "module.py", "--patch", "module.py=VALUE = 9\n")
        self.assertEqual(planned.returncode, 0, planned.stdout + planned.stderr)
        plan = json.loads((self.run.run_dir / "apply" / "plan.json").read_text())
        self.assertEqual(plan["files"], ["module.py"])
        self.assertIn("VALUE = 9", plan["patches"]["module.py"])


class BindingFaithfulnessTests(unittest.TestCase):
    """The binding must be file CONTENT, and must not misrepresent deletions."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Arena")
        git(self.repo, "config", "user.email", "arena@example.com")
        (self.repo / "module.py").write_text("VALUE = 1\n", newline="\n")
        git(self.repo, "add", "module.py")
        git(self.repo, "commit", "-qm", "init")
        self.head = git(self.repo, "rev-parse", "HEAD")
        self.run_dir = self.root / "runs" / "run-x"
        (self.run_dir / "judge").mkdir(parents=True)
        (self.run_dir / "judge" / "scorecard.json").write_text(json.dumps({"winner_slot": "A"}), newline="\n")
        (self.run_dir / "blind-map.json").write_text(json.dumps({"A": "claude"}), newline="\n")
        (self.run_dir / "manifest.json").write_text(json.dumps({"workspace_type": "Build", "source_root": str(self.repo)}), newline="\n")
        (self.run_dir / "worker-runtime.json").write_text(json.dumps({"workers": [
            {"worker_id": "claude", "source_head": self.head},
        ]}), newline="\n")
        self.worker = self.run_dir / "workers" / "claude"
        self.worker.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _produce(self):
        from arena.delivery.winner_binding import produce_winner_binding

        return produce_winner_binding(self.run_dir)

    def test_the_patch_payload_is_file_content_not_diff_text(self):
        """apply_plan writes patches[path] verbatim; a diff there corrupts the file."""
        (self.worker / "diff.patch").write_text(
            "diff --git a/module.py b/module.py\n"
            "--- a/module.py\n"
            "+++ b/module.py\n"
            "@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n", newline="\n")
        snapshot = self.worker / "snapshot"
        snapshot.mkdir()
        (snapshot / "module.py").write_text("VALUE = 2\n", newline="\n")

        binding = self._produce()

        self.assertEqual(binding["patches"]["module.py"], "VALUE = 2\n")
        self.assertNotIn("diff --git", binding["patches"]["module.py"])

    def test_a_deletion_becomes_an_explicit_delete_operation(self):
        """RC04: a real deletion is expressible; it is never an empty file."""
        (self.worker / "diff.patch").write_text(
            "diff --git a/module.py b/module.py\n"
            "deleted file mode 100644\n"
            "--- a/module.py\n"
            "+++ /dev/null\n"
            "@@ -1 +0,0 @@\n-VALUE = 1\n", newline="\n")
        (self.worker / "snapshot").mkdir()
        binding = self._produce()
        self.assertEqual(binding["files"], [])
        self.assertEqual(binding["deletions"], ["module.py"])
        self.assertEqual(binding["patches"], {})
        plan = plan_apply(
            self.repo,
            files=binding["files"],
            patches=binding["patches"],
            deletions=binding["deletions"],
            expected_head=binding["base_head"],
        )
        self.assertEqual([op["op"] for op in plan["operations"]], ["delete"])

    def test_a_binary_snapshot_file_blocks_the_binding(self):
        (self.worker / "diff.patch").write_text("Binary files a/blob.bin and b/blob.bin differ\n", newline="\n")
        snapshot = self.worker / "snapshot"
        snapshot.mkdir()
        (snapshot / "blob.bin").write_bytes(b"\x00\x01\x02")
        with self.assertRaises(Exception) as caught:
            self._produce()
        self.assertIn("BLOCKED", str(caught.exception))
        unsupported = self.run_dir / "apply" / "unsupported-winner-binding.json"
        self.assertTrue(unsupported.exists())
        self.assertIn("blob.bin", unsupported.read_text())


class BindingSpecialModeTests(unittest.TestCase):
    """CR-019: submodule (160000) / symlink (120000) state must never vanish
    from the binding, and a pure chmod (+x/-x) change must be preserved."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        git(self.repo, "config", "user.name", "Arena")
        git(self.repo, "config", "user.email", "arena@example.com")
        (self.repo / "module.py").write_text("VALUE = 1\n", newline="\n")
        git(self.repo, "add", "module.py")
        git(self.repo, "commit", "-qm", "init")
        self.run_dir = self.root / "runs" / "run-special"
        (self.run_dir / "judge").mkdir(parents=True)
        (self.run_dir / "judge" / "scorecard.json").write_text(
            json.dumps({"winner_slot": "A"}), newline="\n")
        (self.run_dir / "blind-map.json").write_text(json.dumps({"A": "claude"}), newline="\n")
        (self.run_dir / "manifest.json").write_text(
            json.dumps({"workspace_type": "Build", "source_root": str(self.repo)}), newline="\n")
        self.worker = self.run_dir / "workers" / "claude"
        self.worker.mkdir(parents=True)
        (self.worker / "diff.patch").write_text("diff --git a/module.py b/module.py\n", newline="\n")

    def tearDown(self):
        self.tmp.cleanup()

    def _commit_gitlink(self, path: str, sha: str) -> str:
        git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{sha},{path}")
        git(self.repo, "commit", "-qm", f"add gitlink {path}")
        return git(self.repo, "rev-parse", "HEAD")

    def _set_head(self, head: str) -> None:
        (self.run_dir / "worker-runtime.json").write_text(
            json.dumps({"workers": [{"worker_id": "claude", "source_head": head}]}), newline="\n")

    def _produce(self):
        from arena.delivery.winner_binding import produce_winner_binding

        return produce_winner_binding(self.run_dir)

    def test_a_deleted_submodule_blocks_the_binding(self):
        """Deleting a gitlink is an unsupported operation, not a silent drop."""
        head = self._commit_gitlink("vendor", "1" * 40)
        self._set_head(head)
        snapshot = self.worker / "snapshot"
        snapshot.mkdir()
        # module.py is present; the gitlink path is absent -> deletion.
        (snapshot / "module.py").write_text("VALUE = 1\n", newline="\n")

        with self.assertRaises(Exception) as caught:
            self._produce()
        self.assertIn("BLOCKED", str(caught.exception))
        unsupported = json.loads(
            (self.run_dir / "apply" / "unsupported-winner-binding.json").read_text()
        )
        entry = next(item for item in unsupported["unsupported"] if item["path"] == "vendor")
        self.assertIn("deletion", entry["reason"])
        self.assertEqual(entry["base"]["mode"], "160000")
        self.assertEqual(entry["base"]["kind"], "commit")

    def test_a_replaced_submodule_blocks_the_binding(self):
        """A gitlink replaced by a regular file is unsupported, not skipped."""
        head = self._commit_gitlink("vendor", "2" * 40)
        self._set_head(head)
        snapshot = self.worker / "snapshot"
        snapshot.mkdir()
        (snapshot / "module.py").write_text("VALUE = 1\n", newline="\n")
        (snapshot / "vendor").write_text("now a regular file\n", newline="\n")

        with self.assertRaises(Exception) as caught:
            self._produce()
        self.assertIn("BLOCKED", str(caught.exception))
        unsupported = json.loads(
            (self.run_dir / "apply" / "unsupported-winner-binding.json").read_text()
        )
        entry = next(item for item in unsupported["unsupported"] if item["path"] == "vendor")
        self.assertIn("submodule", entry["reason"])
        self.assertEqual(entry["base_mode"], "160000")

    def test_a_deleted_symlink_is_still_recorded(self):
        """Regression: the 120000 deletion record survives the reordering."""
        link = self.repo / "link.md"
        link.symlink_to(self.repo / "module.py")
        git(self.repo, "add", "link.md")
        git(self.repo, "commit", "-qm", "add symlink")
        head = git(self.repo, "rev-parse", "HEAD")
        self._set_head(head)
        snapshot = self.worker / "snapshot"
        snapshot.mkdir()
        (snapshot / "module.py").write_text("VALUE = 1\n", newline="\n")

        with self.assertRaises(Exception) as caught:
            self._produce()
        self.assertIn("BLOCKED", str(caught.exception))
        unsupported = json.loads(
            (self.run_dir / "apply" / "unsupported-winner-binding.json").read_text()
        )
        entry = next(item for item in unsupported["unsupported"] if item["path"] == "link.md")
        self.assertIn("deletion", entry["reason"])

    def test_a_pure_exec_bit_change_is_retained(self):
        """chmod +x with identical content must still bind — not be skipped."""
        self._set_head(git(self.repo, "rev-parse", "HEAD"))
        snapshot = self.worker / "snapshot"
        snapshot.mkdir()
        target = snapshot / "module.py"
        target.write_text("VALUE = 1\n", newline="\n")
        target.chmod(0o755)

        binding = self._produce()

        self.assertEqual(binding["files"], ["module.py"])
        self.assertEqual(binding["modes"]["module.py"], 0o755)
        self.assertEqual(binding["patches"]["module.py"], "VALUE = 1\n")
        self.assertFalse(binding["no_changes"])

    def test_an_unchanged_non_executable_file_is_still_skipped(self):
        """Same content, same mode -> unchanged (no phantom operation)."""
        self._set_head(git(self.repo, "rev-parse", "HEAD"))
        snapshot = self.worker / "snapshot"
        snapshot.mkdir()
        (snapshot / "module.py").write_text("VALUE = 1\n", newline="\n")

        binding = self._produce()

        self.assertEqual(binding["files"], [])
        self.assertEqual(binding["deletions"], [])
        self.assertTrue(binding["no_changes"])
