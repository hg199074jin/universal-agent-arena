import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.judge_packet import JudgePacketError, build_judge_packet, freeze_verdict, reveal, verify_evidence
from arena.manifest import create_run
from arena.workspaces import document_manifest


def result_with_identity():
    return {
        "schema_version": "1.0",
        "summary": "Claude Code found /Users/test/private/contract.md issue.",
        "findings": [
            {
                "finding_id": "F-1",
                "statement": "Payment milestone missing.",
                "kind": "risk",
                "evidence_refs": [
                    {
                        "relative_path": "input/contract.md",
                        "locator": "line 2",
                        "excerpt_or_value": "No payment milestone is stated.",
                    }
                ],
                "reasoning": "The clause defines delivery but not payment timing.",
                "counter_evidence": [],
                "limitations": ["Only the supplied excerpt was reviewed."],
                "severity": "important",
                "confidence": 0.8,
                "follow_up": "Request the full payment schedule.",
            }
        ],
        "assumptions": [],
        "unresolved_questions": [],
        "recommendations": [],
    }


class JudgePacketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "contract.md").write_text("Section 3\nNo payment milestone is stated.\n")
        self.run = create_run(self.root, task_sha256="b" * 64, workspace_type="Document")
        # R01: JUDGING is now derived from the event stream — drive the real
        # state machine instead of forging the manifest compatibility view.
        from arena.runtime.lifecycle import transition_run

        for state in ("PREFLIGHT", "INPUT_FROZEN", "QUEUED", "RUNNING",
                     "CANDIDATES_FROZEN", "VERIFYING", "JUDGING"):
            transition_run(self.run, state)
        (self.run.run_dir / "task.md").write_text("# Task\nReview the contract.\n")
        self.run.manifest["source_root"] = str(self.source)
        self.run.manifest["input_manifest"] = document_manifest(self.source)
        for worker_id in ["claude", "codex"]:
            snapshot = self.run.run_dir / "workers" / worker_id / "snapshot"
            snapshot.mkdir(parents=True)
            (snapshot / "result.json").write_text(json.dumps(result_with_identity()))
            (snapshot / "report.md").write_text("Claude Code found /Users/test/private/contract.md issue.\n")
            self.run.manifest["workers"][worker_id]["status"] = "SUCCESS"
            self.run.manifest["workers"][worker_id]["eligible"] = True
        self.run.save_manifest()

    def tearDown(self):
        self.tmp.cleanup()

    def test_packet_removes_identity_and_absolute_paths(self):
        build_judge_packet(self.run, self.root)
        packet_text = "\n".join(path.read_text(errors="replace") for path in (self.run.run_dir / "judge/packet").rglob("*") if path.is_file())
        self.assertNotIn("Claude Code", packet_text)
        self.assertNotIn("/Users/test", packet_text)
        self.assertNotIn("claude", packet_text.lower())
        self.assertNotIn("codex", packet_text.lower())
        self.assertIn("Payment milestone missing.", packet_text)

    def test_early_reveal_is_rejected(self):
        build_judge_packet(self.run, self.root)
        with self.assertRaises(JudgePacketError):
            reveal(self.root, self.run.manifest["run_id"])

    def test_freeze_then_reveal_returns_mapping(self):
        build_judge_packet(self.run, self.root)
        freeze_verdict(self.run, "# Verdict\nEvidence supports F-1.\n", {"verdict": "PASS", "scores": {}})
        revealed = reveal(self.root, self.run.manifest["run_id"])
        self.assertEqual(set(revealed["mapping"].values()), {"claude", "codex"})

    def test_public_slots_stay_stable_from_creation_to_packet(self):
        creation_map = json.loads((self.run.run_dir / "progress-map.json").read_text())
        build_judge_packet(self.run, self.root)
        blind_map = json.loads((self.run.run_dir / "blind-map.json").read_text())
        for slot, worker_id in blind_map.items():
            self.assertEqual(creation_map[slot], worker_id, "judge packet reshuffled a public slot")

    def test_tampering_after_freeze_blocks_reveal(self):
        build_judge_packet(self.run, self.root)
        freeze_verdict(self.run, "# Verdict\nOriginal.\n", {"verdict": "PASS"})
        (self.run.run_dir / "judge/verdict.md").write_text("# Verdict\nTampered.\n")
        with self.assertRaises(JudgePacketError):
            reveal(self.root, self.run.manifest["run_id"])

    def test_evidence_verification_uses_anonymous_slot(self):
        build_judge_packet(self.run, self.root)
        blind_map = json.loads((self.run.run_dir / "blind-map.json").read_text())
        slot = next(slot for slot, worker in blind_map.items() if worker == "claude")
        verified = verify_evidence(self.root, self.run.manifest["run_id"], slot, "F-1")
        self.assertEqual(verified["status"], "verified")
        self.assertNotIn(str(self.source), json.dumps(verified))

    def test_cli_verify_and_freeze_reveal(self):
        build_judge_packet(self.run, self.root)
        blind_map = json.loads((self.run.run_dir / "blind-map.json").read_text())
        slot = next(slot for slot, worker in blind_map.items() if worker == "claude")
        cli = Path(__file__).resolve().parents[2] / "scripts" / "arena.py"
        verified = subprocess.run(
            [sys.executable, str(cli), "verify", self.run.manifest["run_id"], "--slot", slot, "--finding", "F-1", "--root", str(self.root)],
            check=True,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(json.loads(verified.stdout)["status"], "verified")
        verdict = self.root / "verdict.md"
        scorecard = self.root / "scorecard.json"
        verdict.write_text("# Verdict\nSupported.\n")
        scorecard.write_text(json.dumps({"verdict": "PASS"}))
        subprocess.run(
            [sys.executable, str(cli), "freeze", self.run.manifest["run_id"], "--verdict", str(verdict), "--scorecard", str(scorecard), "--root", str(self.root)],
            check=True,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        revealed = subprocess.run(
            [sys.executable, str(cli), "reveal", self.run.manifest["run_id"], "--root", str(self.root)],
            check=True,
            capture_output=True,
            text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(set(json.loads(revealed.stdout)["mapping"].values()), {"claude", "codex"})


if __name__ == "__main__":
    unittest.main()
