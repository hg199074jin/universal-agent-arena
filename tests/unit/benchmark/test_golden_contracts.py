"""D01: golden-case contracts — two-step human confirmation, split integrity,
tombstones, artifact persistence (D-T01/02/03)."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.golden import (
    GoldenEntryRefused,
    GoldenError,
    GoldenLeakRisk,
    GoldenPending,
    _oracle_content_hash,
    confirm,
    propose,
    show,
    tombstone,
)


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()


class TwoStepGatesTests(_Case):
    def test_propose_then_confirm_binding(self):
        record = propose(self.root, case_id="audit-case", version="1.0.0",
                         input_hash="a" * 64, oracle_version="v1", split="dev",
                         claim="total ties to the ledger", project_id="proj-1")
        self.assertEqual(record["status"] if "status" in record else True, True)
        confirmed = confirm(self.root, case_id="audit-case", version="1.0.0",
                           redaction_confirmed=True, authorization_ref="auth-1",
                           reason="reviewed by human", oracle_reviewed_hash=_oracle_content_hash(record),
                           channel="cli_tty", actor="human", human_reviewer="op")
        self.assertEqual(confirmed["status"], "confirmed")
        self.assertEqual(confirmed["claim"], "total ties to the ledger")
        # artifact persisted under the private data root
        artifact = self.root / "benchmark" / "golden" / "cases" / "audit-case" / "1.0.0" / "case.json"
        self.assertTrue(artifact.is_file())
        self.assertEqual(json.loads(artifact.read_text())["claim"], "total ties to the ledger")

    def test_confirm_without_oracle_hash_matches_is_pending(self):
        propose(self.root, case_id="case-x", version="1.0.0", input_hash="b" * 64,
                oracle_version="v1", split="dev", claim="claim text")
        with self.assertRaises(GoldenPending):
            confirm(self.root, case_id="case-x", version="1.0.0", redaction_confirmed=True,
                    authorization_ref="a", reason="r", oracle_reviewed_hash="0" * 64,
                    channel="cli_tty", actor="human", human_reviewer="op")

    def test_reasonless_confirm_refused(self):
        propose(self.root, case_id="case-y", version="1.0.0", input_hash="c" * 64,
                oracle_version="v1", split="dev", claim="claim text")
        with self.assertRaises(GoldenEntryRefused):
            confirm(self.root, case_id="case-y", version="1.0.0", redaction_confirmed=True,
                    authorization_ref="a", reason="  ", oracle_reviewed_hash=_oracle_content_hash({"claim": "claim text"}),
                    channel="cli_tty", actor="human", human_reviewer="op")

    def test_unredacted_confirm_refused(self):
        propose(self.root, case_id="case-z", version="1.0.0", input_hash="d" * 64,
                oracle_version="v1", split="dev", claim="claim text")
        with self.assertRaises(GoldenEntryRefused):
            confirm(self.root, case_id="case-z", version="1.0.0", redaction_confirmed=False,
                    authorization_ref="a", reason="r", oracle_reviewed_hash=_oracle_content_hash({"claim": "claim text"}),
                    channel="cli_tty", actor="human", human_reviewer="op")

    def test_non_human_channel_refused(self):
        propose(self.root, case_id="case-ch", version="1.0.0", input_hash="e" * 64,
                oracle_version="v1", split="dev", claim="claim text")
        with self.assertRaises(GoldenEntryRefused):
            confirm(self.root, case_id="case-ch", version="1.0.0", redaction_confirmed=True,
                    authorization_ref="a", reason="r", oracle_reviewed_hash=_oracle_content_hash({"claim": "claim text"}),
                    channel="skill", actor="human", human_reviewer="op")

    def test_ai_self_eval_proposal_refused(self):
        with self.assertRaises(GoldenEntryRefused):
            propose(self.root, case_id="case-ai", version="1.0.0", input_hash="f" * 64,
                    oracle_version="v1", split="dev", claim="x",
                    provenance={"source": "ai_self_eval", "status": "pending"})

    def test_tombstone_requires_authorization_and_reason(self):
        propose(self.root, case_id="case-t", version="1.0.0", input_hash="1" * 64,
                oracle_version="v1", split="dev", claim="claim text")
        with self.assertRaises(GoldenEntryRefused):
            tombstone(self.root, case_id="case-t", version="1.0.0",
                     authorization_ref="", reason="")
        record = tombstone(self.root, case_id="case-t", version="1.0.0",
                          authorization_ref="auth", reason="obsolete")
        self.assertTrue(record["tombstoned"])
        with self.assertRaises(GoldenError):
            propose(self.root, case_id="case-t", version="2.0.0", input_hash="2" * 64,
                    oracle_version="v1", split="dev", claim="revival attempt")


class SplitIntegrityTests(_Case):
    def test_same_project_different_split_refused(self):
        propose(self.root, case_id="case-a", version="1.0.0", input_hash="a" * 64,
                oracle_version="v1", split="dev", claim="a", project_id="proj-1")
        # make the first CONFIRMED so it anchors the split rule
        confirm(self.root, case_id="case-a", version="1.0.0", redaction_confirmed=True,
                authorization_ref="auth", reason="r", oracle_reviewed_hash=_oracle_content_hash({"claim": "a"}),
                channel="cli_tty", actor="human", human_reviewer="op")
        with self.assertRaises(GoldenLeakRisk):
            propose(self.root, case_id="case-b", version="1.0.0", input_hash="b" * 64,
                    oracle_version="v1", split="holdout", claim="b", project_id="proj-1")

    def test_same_task_family_different_split_refused(self):
        propose(self.root, case_id="case-f1", version="1.0.0", input_hash="a" * 64,
                oracle_version="v1", split="dev", claim="a", task_family="recon")
        confirm(self.root, case_id="case-f1", version="1.0.0", redaction_confirmed=True,
                authorization_ref="auth", reason="r", oracle_reviewed_hash=_oracle_content_hash({"claim": "a"}),
                channel="cli_tty", actor="human", human_reviewer="op")
        with self.assertRaises(GoldenLeakRisk):
            propose(self.root, case_id="case-f2", version="1.0.0", input_hash="b" * 64,
                    oracle_version="v1", split="holdout", claim="b", task_family="recon")

    def test_same_near_duplicate_key_different_split_refused(self):
        propose(self.root, case_id="case-n1", version="1.0.0", input_hash="a" * 64,
                oracle_version="v1", split="dev", claim="a", near_duplicate_key="nd-1")
        confirm(self.root, case_id="case-n1", version="1.0.0", redaction_confirmed=True,
                authorization_ref="auth", reason="r", oracle_reviewed_hash=_oracle_content_hash({"claim": "a"}),
                channel="cli_tty", actor="human", human_reviewer="op")
        import arena.benchmark.golden as golden

        with self.assertRaises(golden.GoldenLeakRisk):
            golden.propose(self.root, case_id="case-n2", version="1.0.0", input_hash="b" * 64,
                          oracle_version="v1", split="holdout", claim="b",
                          near_duplicate_key="nd-1")

    def test_unrelated_projects_may_differ(self):
        propose(self.root, case_id="case-u1", version="1.0.0", input_hash="a" * 64,
                oracle_version="v1", split="dev", claim="a", project_id="proj-1")
        confirm(self.root, case_id="case-u1", version="1.0.0", redaction_confirmed=True,
                authorization_ref="auth", reason="r", oracle_reviewed_hash=_oracle_content_hash({"claim": "a"}),
                channel="cli_tty", actor="human", human_reviewer="op")
        record = propose(self.root, case_id="case-u2", version="1.0.0", input_hash="b" * 64,
                        oracle_version="v1", split="holdout", claim="b", project_id="proj-2")
        self.assertEqual(record["split"], "holdout")


class ShowTests(_Case):
    def test_show_only_confirmed(self):
        propose(self.root, case_id="case-s", version="1.0.0", input_hash="a" * 64,
                oracle_version="v1", split="dev", claim="secret claim")
        with self.assertRaises(GoldenError):
            show(self.root, case_id="case-s")
        confirm(self.root, case_id="case-s", version="1.0.0", redaction_confirmed=True,
                authorization_ref="auth", reason="r", oracle_reviewed_hash=_oracle_content_hash({"claim": "secret claim"}),
                channel="cli_tty", actor="human", human_reviewer="op")
        record = show(self.root, case_id="case-s")
        self.assertEqual(record["claim"], "secret claim")


if __name__ == "__main__":
    unittest.main()
