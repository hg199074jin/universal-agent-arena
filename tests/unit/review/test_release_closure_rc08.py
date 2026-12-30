"""RC08 RED-GREEN: a generic, input-scoped baseline for non-financial tasks.

On 5708fa4 ``derive_baseline`` only produced facts from contracts, payments and
approval rules.  A clean policy memo, a code task with no anomalies, or a Build
spec therefore got ``reasons = ["no_verified_fact"]`` and could never reach
``content_status: complete`` — and ``freeze_verdict`` refuses every run whose
baseline is not complete.  "No anomaly found" was indistinguishable from
"missing input", which is exactly the false blocking the release audit found.

The fix keeps the payment/contract extractor as an optional domain component
and adds an independent generic layer: frozen task content + acceptance
requirements, input inventory/hash/format coverage, deterministic input facts,
pending checks and unknowns.  Build runs derive the same layer from the frozen
spec, source HEAD and acceptance command/results instead of requiring invoices.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import sys
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.baseline import derive_baseline, freeze_baseline, load_baseline
from arena.review.rubric import build_rubric
from arena.runtime.events import replay


def _ingest_plain(run, files: dict[str, str]):
    source = run.run_dir / "prepared-input"
    source.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        path = source / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return ingest_snapshot(run.run_dir, source)


def _run(root: Path, workspace_type: str = "Document", config=None):
    run = create_run(
        root,
        task_sha256="a" * 64,
        workspace_type=workspace_type,
        config=config or default_config(),
    )
    run.run_dir.mkdir(parents=True, exist_ok=True)
    return run


class GenericBaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_plain_policy_memo_reaches_a_complete_baseline(self):
        run = _run(self.root)
        (run.run_dir / "task.md").write_text(
            "# 任务\n审阅制度文件并说明适用范围。\n\n"
            "## 验收标准\n- 引用制度原文\n- 说明适用主体\n",
            encoding="utf-8",
        )
        snapshot = _ingest_plain(run, {
            "policy.md": "# 费用报销制度\n\n本制度适用于全体员工。\n\n单笔报销超过 500 元需主管审批。\n",
        })
        content = derive_baseline(
            run.run_dir,
            rubric=build_rubric("Document"),
            task_hash=hashlib.sha256((run.run_dir / "task.md").read_bytes()).hexdigest(),
            input_snapshot_hash=snapshot.snapshot_hash,
            extractor_version=snapshot.extractor_version,
        )
        self.assertEqual(content["content_status"], "complete")
        self.assertTrue(content["complete"])
        self.assertEqual(content["verified_facts"], [], "no financial facts were invented")
        generic = content["generic_baseline"]
        self.assertEqual(generic["rule_version"], "arena.review.generic-baseline/1.0")
        self.assertEqual([item["relative_path"] for item in generic["inputs"]], ["policy.md"])
        self.assertEqual(generic["inputs"][0]["sha256"], snapshot.manifest["files"][0]["sha256"])
        self.assertTrue(generic["verified_facts"])
        self.assertTrue(any("policy.md" in fact["statement"] for fact in generic["verified_facts"]))
        self.assertTrue(generic["task"]["requirements"])
        self.assertTrue(all(
            requirement["status"] == "pending"
            for requirement in generic["task"]["requirements"]
        ))

    def test_a_code_task_with_no_anomaly_is_not_missing_a_fact(self):
        run = _run(self.root)
        (run.run_dir / "task.md").write_text("# Task\nReview the helper.\n")
        snapshot = _ingest_plain(run, {
            "README.md": "# helper\n\nUsage: `helper.answer()`\n",
            "src/helper.py": "def answer():\n    return 42\n",
        })
        content = derive_baseline(
            run.run_dir,
            rubric=build_rubric("Document"),
            input_snapshot_hash=snapshot.snapshot_hash,
        )
        self.assertTrue(content["complete"], content["content_status"])
        self.assertEqual(len(content["generic_baseline"]["inputs"]), 2)
        formats = content["generic_baseline"]["format_coverage"]["formats"]
        self.assertIn("markdown", formats)
        self.assertIn("text", formats)

    def test_acceptance_requirements_are_pending_checks_not_verified_facts(self):
        run = _run(self.root)
        (run.run_dir / "task.md").write_text(
            "# 任务\n检查代码。\n\n## Acceptance criteria\n- must pass unit tests\n- no unsafe eval\n",
            encoding="utf-8",
        )
        snapshot = _ingest_plain(run, {"notes.md": "ordinary notes\n"})
        content = derive_baseline(
            run.run_dir,
            rubric=build_rubric("Document"),
            input_snapshot_hash=snapshot.snapshot_hash,
        )
        requirements = content["generic_baseline"]["task"]["requirements"]
        statements = " ".join(item["statement"] for item in requirements)
        self.assertIn("must pass unit tests", statements)
        self.assertIn("no unsafe eval", statements)
        pending = content["generic_baseline"]["pending_checks"]
        self.assertEqual(len(pending), len(requirements))
        self.assertTrue(all(item["status"] == "unverified" for item in pending))
        # Pending requirements never leak into verified facts by wording alone.
        verified = " ".join(fact["statement"] for fact in content["generic_baseline"]["verified_facts"])
        self.assertNotIn("must pass unit tests", verified)

    def test_an_unsupported_only_input_stays_incomplete(self):
        run = _run(self.root)
        (run.run_dir / "task.md").write_text("# Task\nx\n")
        source = run.run_dir / "prepared-input"
        source.mkdir()
        (source / "blob.bin").write_bytes(b"\x00\x01\x02")
        snapshot = ingest_snapshot(run.run_dir, source)
        content = derive_baseline(
            run.run_dir,
            rubric=build_rubric("Document"),
            input_snapshot_hash=snapshot.snapshot_hash,
        )
        self.assertFalse(content["complete"])
        self.assertIn("no_parsed_input", content["content_status"])
        self.assertEqual(content["verified_facts"], [])
        self.assertTrue(content["coverage_limitations"])

    def test_frozen_generic_content_is_bound_and_rewriting_it_is_refused(self):
        run = _run(self.root)
        (run.run_dir / "task.md").write_text("# Task\nReview memo.\n")
        snapshot = _ingest_plain(run, {"memo.md": "The memo is ordinary.\n"})
        frozen = freeze_baseline(
            run.run_dir,
            rubric=build_rubric("Document"),
            task_hash=hashlib.sha256((run.run_dir / "task.md").read_bytes()).hexdigest(),
            input_snapshot_hash=snapshot.snapshot_hash,
        )
        self.assertTrue(frozen["complete"], frozen["content_status"])
        events = [event.event for event in replay(run.run_dir / "events.jsonl")]
        self.assertEqual([event["kind"] for event in events].count("BASELINE_FROZEN"), 1)
        path = run.run_dir / "review" / "baseline" / "baseline.json"
        document = json.loads(path.read_text())
        document["generic_baseline"]["inputs"][0]["relative_path"] = "rewritten.md"
        path.write_text(json.dumps(document))
        with self.assertRaises(RuntimeError):
            load_baseline(run.run_dir)

    def test_one_frozen_baseline_reuses_the_same_generic_content(self):
        run = _run(self.root)
        (run.run_dir / "task.md").write_text("# Task\nReview memo.\n")
        snapshot = _ingest_plain(run, {"memo.md": "The memo is ordinary.\n"})
        first = freeze_baseline(
            run.run_dir,
            rubric=build_rubric("Document"),
            input_snapshot_hash=snapshot.snapshot_hash,
        )
        second = freeze_baseline(
            run.run_dir,
            rubric=build_rubric("Document"),
            input_snapshot_hash=snapshot.snapshot_hash,
        )
        self.assertEqual(first["baseline_hash"], second["baseline_hash"])
        self.assertEqual(first["generic_baseline"], second["generic_baseline"])
        events = [event.event for event in replay(run.run_dir / "events.jsonl")]
        self.assertEqual([event["kind"] for event in events].count("BASELINE_FROZEN"), 1)


class BuildBaselineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _repo(self) -> str:
        repo = self.root / "source-repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Arena"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "arena@localhost"], cwd=repo, check=True)
        (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=repo, check=True)
        subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=repo, check=True, text=True, capture_output=True
        ).stdout.strip()

    def _build_run(self, *, acceptance: bool):
        config = default_config()
        config.agents = {"claude": AgentConfig(command="fake", enabled=True)}
        config.workspace_type = "Build"
        config.acceptance_argv = [sys.executable, "-m", "unittest", "discover"] if acceptance else None
        run = _run(self.root, "Build", config=config)
        head = self._repo()
        spec = "修复 add()，要求：\n\n## 验收标准\n- python3 -m unittest 通过\n"
        (run.run_dir / "task.md").write_text(spec, encoding="utf-8")
        run.manifest["input_manifest"] = {
            "head": head, "clean": True, "status": "", "fingerprint": {"head": head},
        }
        run.manifest["source_head"] = head
        run.manifest["workers"] = {
            "claude": {
                "status": "COMPLETED", "eligible": True,
                "postrun_verification": {
                    "status": "PASSED", "passed": True, "returncode": 0,
                    "argv_id": "argv:" + "1" * 64, "stdout_hash": "2" * 64,
                    "isolated_post_run": True,
                },
            }
        }
        run.save_manifest()
        return run, head, hashlib.sha256(spec.encode()).hexdigest()

    def test_build_baseline_uses_spec_head_and_acceptance_not_invoices(self):
        run, head, spec_hash = self._build_run(acceptance=True)
        content = derive_baseline(
            run.run_dir, rubric=build_rubric("Build"), task_hash=spec_hash,
        )
        self.assertTrue(content["complete"], content["content_status"])
        self.assertEqual(content["verified_facts"], [])
        build = content["generic_baseline"]["build"]
        self.assertEqual(build["spec_sha256"], spec_hash)
        self.assertEqual(build["source_head"], head)
        self.assertEqual(build["acceptance_argv"], [sys.executable, "-m", "unittest", "discover"])
        # CR-004: acceptance results are keyed anonymously (public slot or a
        # deterministic opaque ref) — never by the raw worker id.
        results = build["acceptance_results"]
        self.assertEqual(len(results), 1)
        self.assertNotIn("claude", results)
        self.assertEqual(next(iter(results.values()))["status"], "PASSED")
        self.assertTrue(build["acceptance_required"])
        self.assertTrue(content["generic_baseline"]["task"]["requirements"])

    def test_build_without_acceptance_command_is_incomplete(self):
        run, _, spec_hash = self._build_run(acceptance=False)
        content = derive_baseline(
            run.run_dir, rubric=build_rubric("Build"), task_hash=spec_hash,
        )
        self.assertFalse(content["complete"])
        self.assertIn("build_acceptance_not_configured", content["content_status"])

    def test_build_without_a_frozen_head_is_incomplete(self):
        run, _, spec_hash = self._build_run(acceptance=True)
        run.manifest["input_manifest"] = {}
        run.manifest["source_head"] = ""
        run.save_manifest()
        content = derive_baseline(
            run.run_dir, rubric=build_rubric("Build"), task_hash=spec_hash,
        )
        self.assertFalse(content["complete"])
        self.assertIn("build_source_head_missing", content["content_status"])


if __name__ == "__main__":
    unittest.main()
