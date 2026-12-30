"""Phase R follow-up / V4 / S07-S09: ClaimSnapshot v1->v2, Deep review, delivery.

RED facts (d84d1d8-era code, read before writing):

* ``deep.py`` never materialised a ClaimSnapshot. It read ``workers/*/result.json``
  directly (``_load_claims``), so the "candidate" the judges scored was the raw
  worker glob — the exact defect 10-core-contracts §4 forbids ("build_evidence_context
  不得回退 glob 原始 workers").
* ``_consolidated_correction`` computed a ``new_candidate_hash`` from the
  CORRECTION RECORD (old hash + action + statements), never from the revised
  claim set, and never wrote a revised snapshot. So "V2" was a hash of a note,
  not a document: no downstream consumer could read the corrected claims.
* ``judge_review`` accepted ANY ``scores`` dict as long as a ``score_source``
  was present — a single ``{"accuracy": 2.0}`` was a valid score, and
  ``{"accuracy": True}`` / NaN / unknown dimensions were never rejected.
* ``synthesis.build_delivery`` emitted ``- **{claim_id}**: included — {reason}``
  — a delivery whose entire body was claim ids and the operator's reason. The
  business facts (amount, period, statement, evidence) never reached the
  document, and ``_candidate_claims`` globbed workers again.
* ``export.export_delivery`` read ``claim["statement"]``/``claim["amount"]``
  fields that ``build_delivery`` never produced, so Word/Excel/PDF rendered
  empty columns for every real delivery.

These tests fail on that code and pass only when the V4 chain is real:
V1 snapshot -> challenges -> correction -> V2 snapshot -> judges -> chief ->
synthesis -> export, all bound to hashes that are re-read from disk.
"""
import json
import re
import tempfile
import unittest
import zlib
from pathlib import Path

from arena.delivery.export import export_delivery
from arena.delivery.synthesis import build_delivery
from arena.delivery.version import RunContext, create_decision
from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.claims import load_snapshot, snapshot_v1, snapshot_v2
from arena.review.deep import run_deep_review
from arena.review.rubric import build_rubric


def pdf_text_layer(path: Path) -> str:
    """Decode the text-PDF's hex Tj strings (UniGB-UCS2-H == UTF-16BE)."""
    data = path.read_bytes()
    texts: list[str] = []
    for match in re.finditer(rb"stream\r?\n", data):
        end = data.find(b"endstream", match.end())
        if end < 0:
            continue
        raw = data[match.end():end]
        try:
            content = zlib.decompress(raw)
        except zlib.error:
            content = raw
        for literal in re.finditer(rb"<([0-9A-Fa-f]+)>\s*Tj", content):
            texts.append(bytes.fromhex(literal.group(1).decode("ascii")).decode("utf-16-be"))
    return "\n".join(texts)

LEDGER = """id,date,contract,invoice,amount,payment_status
P001,2025-01-10,C01,INV001,5000.00,paid
P002,2025-01-20,C01,INV001,5000.00,paid
P003,2025-02-01,C02,INV002,5000.00,paid
P004,2025-02-02,C03,INV003,3800.00,paid
P005,2025-03-01,C04,INV004,1200.00,paid
P006,2025-04-01,C05,INV005,6000.00,paid
"""

CONTRACT = """# 合成服务合同摘要

C01 合同总额 5000.00 元，对应发票 INV001 仅应支付一次。
C02 合同总额 5000.00 元，对应发票 INV002 合法单次支付。
C03 合同总额 3800.00 元，对应发票 INV003 合法单次支付。
C04 合同总额 1200.00 元，对应发票 INV004。
C05 合同最高支付金额 5835.00 元，未见合同变更。
"""

PAYMENT = """# 付款确认

P001、P002 均实际全额支付，未退款或冲销。
P003、P004、P005 均为正常单次付款。
P006 实际支付 6000.00 元。
"""


class _DeepRun:
    """A real run directory: real anchors, real eligible frozen candidates."""

    def __init__(self, root: Path):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = root
        source = Path(self.tmp.name) / "input"
        source.mkdir(parents=True)
        (source / "ledger.csv").write_text(LEDGER)
        (source / "contract.md").write_text(CONTRACT)
        (source / "payment.md").write_text(PAYMENT)
        self.run = create_run(root, task_sha256="a" * 64, workspace_type="Document")
        self.run.run_dir.mkdir(parents=True, exist_ok=True)
        (self.run.run_dir / "task.md").write_text("# 审计任务\n核对付款与合同。\n")
        ingest_snapshot(self.run.run_dir, source)
        self.anchors = json.loads((self.run.run_dir / "evidence" / "anchors.json").read_text())
        self.by_row: dict[str, str] = {}
        for anchor_id, anchor in sorted(self.anchors.items()):
            row = (anchor.get("locator_payload") or {}).get("row_id")
            if row:
                self.by_row.setdefault(row, anchor_id)

    def close(self):
        self.tmp.cleanup()

    def row(self, row_id: str) -> str:
        return self.by_row[row_id]

    def row_ref(self, row_id: str, path: str = "ledger.csv") -> dict:
        anchor_id = self.row(row_id)
        return {
            "anchor_id": anchor_id,
            "relative_path": path,
            "locator": f"row {row_id}",
            "excerpt_or_value": self.anchors[anchor_id]["excerpt_or_value"],
        }

    def slot_of(self, worker_id: str) -> str:
        progress = json.loads((self.run.run_dir / "progress-map.json").read_text())
        for slot, worker in progress.items():
            if worker == worker_id:
                return slot
        raise AssertionError(f"worker {worker_id!r} has no slot")

    def record_fixture_support(self) -> None:
        """RC07 fixture: publish explicit test-only L3/L4 records.

        These tests exercise delivery/strategy/export mechanics, not the
        professional judgement (RC07 has its own tests). The fixture still has
        to satisfy the real gate: a claim without an immutable support record is
        not deliverable, so every non-withdrawn claim gets an explicit
        ``test_fixture`` record bound to the LATEST snapshot.
        """
        from arena.review.claims import latest_snapshot
        from arena.review.support import record_support

        snapshot = latest_snapshot(self.run.run_dir) or snapshot_v1(
            self.run.run_dir, rubric=build_rubric("Document")
        )
        for claim in snapshot.get("claims") or []:
            if claim.get("status") == "withdrawn":
                continue
            record_support(
                self.run.run_dir,
                claim=claim,
                snapshot_sha256=snapshot["snapshot_sha256"],
                support_status="supported",
                sufficiency_status="sufficient",
                reason="explicit test fixture support (delivery mechanics test)",
                supporting_refs=[
                    ref.get("anchor_id") for ref in claim.get("evidence_refs") or []
                    if isinstance(ref, dict) and ref.get("anchor_id")
                ],
                checks=[],
                rubric_hash=claim.get("rubric_hash"),
                evaluator_source="test_fixture",
            )

    def freeze_verdict_artifacts(self, winner_slot: str | None = None) -> None:
        """The anonymous projection delivery depends on (judge/verdict.md +
        scorecard.json). Delivery is refused without a frozen verdict, so a
        fixture that wants to deliver must have one — writing it here keeps
        that precondition visible instead of weakening the refusal.

        The winning slot defaults to the slot that actually holds the decided
        claims: the winner strategy now SELECTS claims by slot (F6), so a
        scorecard naming an unrelated slot would (correctly) deliver nothing.
        """
        judge = self.run.run_dir / "judge"
        judge.mkdir(parents=True, exist_ok=True)
        (judge / "verdict.md").write_text("# Verdict\nsynthetic fixture verdict\n")
        slot = winner_slot or self.slot_of("claude")
        (judge / "scorecard.json").write_text(json.dumps({"winner_slot": slot, "accuracy": 80}))
        self.record_fixture_support()

    def write_result(self, worker_id: str, findings: list[dict], *, eligible: bool = True) -> None:
        worker_dir = self.run.run_dir / "workers" / worker_id
        worker_dir.mkdir(parents=True, exist_ok=True)
        (worker_dir / "result.json").write_text(json.dumps({
            "schema_version": "1.0", "summary": f"{worker_id} findings",
            "findings": findings, "assumptions": [],
            "unresolved_questions": [], "recommendations": [],
        }))
        manifest_path = self.run.run_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        manifest.setdefault("workers", {})[worker_id] = {
            "status": "SUCCESS", "eligible": eligible, "current_attempt_id": f"a-{worker_id}",
        }
        manifest.setdefault("workspace_type", "Document")
        manifest.setdefault("strategy", "review")
        manifest.setdefault("review_depth", "Deep")
        manifest.setdefault("run_id", self.run.manifest["run_id"])
        manifest_path.write_text(json.dumps(manifest))
        (self.run.run_dir / "progress-map.json").write_text(
            json.dumps({chr(ord("A") + i): wid for i, wid in enumerate(sorted(manifest["workers"]))})
        )
        from arena.runtime.events import append

        append(
            self.run.run_dir / "events.jsonl", "RESULT_FROZEN",
            {"attempt_id": f"a-{worker_id}", "eligible": eligible},
            idempotency_key=f"result-frozen:a-{worker_id}",
            run_id=self.run.manifest["run_id"],
        )


# The V1 candidate A carries the error claim X ("C02 is a duplicate payment")
# plus the true O1 duplicate. B/C/D repeat X so the majority is WRONG.
ERROR_CLAIM_X = "C02/INV002 存在重复支付，同一发票被支付两次。"


def _finding(finding_id: str, statement: str, refs: list[dict], *, kind: str = "fact",
             amount: str | None = None, period: str | None = None) -> dict:
    return {
        "finding_id": finding_id, "statement": statement, "kind": kind,
        "subject": statement[:24], "period": period, "amount_decimal": amount,
        "evidence_refs": refs, "reasoning": "r", "counter_evidence": [],
        "limitations": [], "severity": "high", "confidence": 0.9, "follow_up": "none",
    }


class ClaimSnapshotTests(unittest.TestCase):
    """S07 part 1: the snapshot is a real, hash-bound document."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.h = _DeepRun(self.root)
        self.h.write_result("claude", [
            _finding("F-1", "C01/INV001 被重复支付，超出应付 5000.00 元。",
                     [self.h.row_ref("r1"), self.h.row_ref("r2")], amount="5000.00"),
            _finding("F-2", ERROR_CLAIM_X, [self.h.row_ref("r3")], amount="5000.00"),
        ])

    def tearDown(self):
        self.h.close()

    def test_v1_snapshot_is_materialised_with_real_content_and_hash(self):
        snap = snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        self.assertEqual(snap["version"], 1)
        self.assertTrue(snap["snapshot_id"])
        self.assertTrue(snap["snapshot_sha256"])
        # It is on disk and re-readable by its own hash.
        on_disk = load_snapshot(self.h.run.run_dir, version=1)
        self.assertEqual(on_disk["snapshot_sha256"], snap["snapshot_sha256"])
        slot = self.h.slot_of("claude")
        ids = [claim["claim_id"] for claim in on_disk["claims"]]
        self.assertEqual(sorted(ids), sorted([f"{slot}:F-1", f"{slot}:F-2"]))
        # Stable ids, never the statement text.
        self.assertNotIn(ERROR_CLAIM_X, ids)
        first = next(c for c in on_disk["claims"] if c["claim_id"] == f"{slot}:F-1")
        self.assertEqual(first["statement"], "C01/INV001 被重复支付，超出应付 5000.00 元。")
        self.assertEqual(first["amount_decimal"], "5000.00")
        self.assertEqual(first["public_slot"], slot)
        self.assertEqual(first["source_finding_id"], "F-1")
        self.assertEqual(len(first["evidence_refs"]), 2)
        # The anchor payload travels WITH the claim (not just an id set).
        ref = first["evidence_refs"][0]
        self.assertTrue(ref["content_hash"])
        self.assertTrue(ref["file_id"])
        self.assertTrue(ref["locator_payload"])
        # The claim itself carries the bindings a downstream consumer checks.
        self.assertTrue(first["input_snapshot_hash"])
        self.assertTrue(first["rubric_hash"])

    def test_v2_withdraws_x_and_accepts_only_verified_new_claim_y(self):
        snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        slot = self.h.slot_of("claude")
        # Y = the true C05 over-cap fact, on a real C05 anchor + P006 row.
        y_refs = [self.h.row_ref("r6")]
        snap2 = snapshot_v2(
            self.h.run.run_dir,
            withdrawn=[f"{slot}:F-2"],
            new_claims=[{
                "claim_id": f"{slot}:F-9",
                "statement": "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。",
                "amount_decimal": "165.00",
                "evidence_refs": y_refs,
            }],
            rubric=build_rubric("Document"),
        )
        self.assertEqual(snap2["version"], 2)
        self.assertEqual(snap2["previous_sha256"], load_snapshot(self.h.run.run_dir, version=1)["snapshot_sha256"])
        by_id = {claim["claim_id"]: claim for claim in snap2["claims"]}
        self.assertEqual(by_id[f"{slot}:F-2"]["status"], "withdrawn")
        self.assertEqual(by_id[f"{slot}:F-9"]["status"], "accepted")
        self.assertEqual(by_id[f"{slot}:F-9"]["amount_decimal"], "165.00")
        self.assertEqual(by_id[f"{slot}:F-1"]["status"], "accepted")
        # V1 is NEVER modified.
        v1 = load_snapshot(self.h.run.run_dir, version=1)
        self.assertEqual(v1["snapshot_sha256"], snap2["previous_sha256"])
        self.assertNotIn(f"{slot}:F-9", [claim["claim_id"] for claim in v1["claims"]])
        # V2's hash is the CONTENT hash: re-reading the file proves it.
        again = load_snapshot(self.h.run.run_dir, version=2)
        self.assertEqual(again["snapshot_sha256"], snap2["snapshot_sha256"])
        self.assertEqual(again["claims"], snap2["claims"])

    def test_new_claim_on_an_irrelevant_anchor_is_refused(self):
        snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        slot = self.h.slot_of("claude")
        # The anchor resolves, but its excerpt does not support the statement.
        snap2 = snapshot_v2(
            self.h.run.run_dir,
            withdrawn=[],
            new_claims=[{
                "claim_id": f"{slot}:F-8",
                "statement": "C03/INV003 被重复支付。",
                "evidence_refs": [{
                    "anchor_id": self.h.row("r3"),
                    "excerpt_or_value": "P004,2025-02-02,C03,INV003,3800.00,paid",
                    "locator": "row r3", "relative_path": "ledger.csv",
                }],
            }],
            rubric=build_rubric("Document"),
        )
        by_id = {claim["claim_id"]: claim for claim in snap2["claims"]}
        self.assertEqual(by_id[f"{slot}:F-8"]["status"], "unresolved")
        self.assertTrue(by_id[f"{slot}:F-8"]["limitations"])
        self.assertIn("F-8", json.dumps(snap2["refused"]))

    def test_unknown_anchor_new_claim_is_refused(self):
        snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        slot = self.h.slot_of("claude")
        snap2 = snapshot_v2(
            self.h.run.run_dir, withdrawn=[],
            new_claims=[{"claim_id": f"{slot}:F-7", "statement": "虚构事实。",
                         "evidence_refs": [{"anchor_id": "A-does-not-exist"}]}],
            rubric=build_rubric("Document"),
        )
        by_id = {claim["claim_id"]: claim for claim in snap2["claims"]}
        self.assertNotEqual(by_id[f"{slot}:F-7"]["status"], "accepted")

    def test_a_non_finite_snapshot_is_refused_not_a_crash(self):
        """F20: a snapshot holding NaN cannot be canonically hashed.

        ``_canonical`` uses ``allow_nan=False``, so the ValueError escaped
        ``load_snapshot`` as an unhandled exception: a 500 from the Web review
        endpoint and a crash for every other reader. A snapshot that cannot be
        hashed is a REFUSED snapshot.
        """
        from arena.review.claims import ClaimSnapshotError, load_snapshot

        snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        path = self.h.run.run_dir / "review" / "claims" / "v1.json"
        payload = json.loads(path.read_text())
        payload["claims"][0]["confidence"] = float("nan")
        # json.dumps writes NaN by default; the reader must refuse it.
        path.write_text(json.dumps(payload, ensure_ascii=False))
        with self.assertRaises(ClaimSnapshotError) as caught:
            load_snapshot(self.h.run.run_dir, version=1)
        self.assertIn("canonically hashable", str(caught.exception))


class DeepSnapshotChainTests(unittest.TestCase):
    """S07/S08: Deep consumes the snapshots, not the raw worker glob."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.h = _DeepRun(self.root)
        # A carries O1 + the error X. B/C/D also claim X (wrong majority).
        self.h.write_result("claude", [
            _finding("F-1", "C01/INV001 被重复支付，超出应付 5000.00 元。",
                     [self.h.row_ref("r1"), self.h.row_ref("r2")], amount="5000.00"),
            _finding("F-2", ERROR_CLAIM_X, [self.h.row_ref("r3")], amount="5000.00"),
        ])
        for worker in ("codex", "agy", "opencode"):
            self.h.write_result(worker, [_finding("F-2", ERROR_CLAIM_X, [self.h.row_ref("r3")])])

    def tearDown(self):
        self.h.close()

    def test_judge_and_correction_receive_the_snapshot_not_the_worker_glob(self):
        from arena.review.evaluators import JUDGE_SCHEMA_HINT  # noqa: F401  (import parity)

        calls = []
        self_anchor = self.h.row("r6")
        excerpt = self.h.anchors[self_anchor]["excerpt_or_value"]

        class Evaluator:
            supports_challenges = True
            supports_correction = True
            supports_chief = True

            def __call__(self, *, role=None, kind="judge", **kw):
                calls.append((kind, role, kw))
                if kind == "challenger":
                    return {"challenges": [{
                        "claim": ERROR_CLAIM_X, "dispute_position": ERROR_CLAIM_X,
                        "counter_evidence_refs": [self_anchor],
                        "reason": "P003 是不同合同不同发票的单次付款",
                        "suggestion": "撤回该主张",
                    }]}
                if kind == "correction":
                    return {
                        "action": "revise",
                        "withdrawn_claims": [ERROR_CLAIM_X],
                        "new_claims": [{
                            "statement": "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。",
                            "amount_decimal": "165.00",
                            "subject": "C05",
                            # A new claim must quote the excerpt it relies on:
                            # a bare anchor id cannot be rejected by the V2 gate
                            # (F2), so the production contract requires one.
                            "evidence_refs": [{
                                "anchor_id": self_anchor,
                                "excerpt_or_value": excerpt,
                            }],
                        }],
                        "rationale": "X 无支持；Y 由 P006 与 C05 合同支撑",
                    }
                if kind == "chief":
                    return {"resolutions": [
                        {"dispute_id": d["dispute_id"], "resolution": "accepted",
                         "reason": "P003 与 INV001 无关", "evidence_refs": [self_anchor]}
                        for d in kw.get("disputes") or []
                    ]}
                if kind == "evidence_domain":
                    return {"claims": [
                        {"claim_id": claim.get("claim_id"), "support": "supported",
                         "sufficiency": "sufficient",
                         "supporting_refs": [
                             ref.get("anchor_id") for ref in claim.get("refs") or []
                             if isinstance(ref, dict) and ref.get("anchor_id")
                         ],
                         "reason": "cited anchors support the revised statement"}
                        for claim in kw.get("claims") or []
                    ]}
                raise AssertionError(kind)

        self_anchor = self.h.row("r6")
        report = run_deep_review(self.h.run.run_dir, judge_evaluator=Evaluator())
        self.assertTrue(report.completed, report.reason)

        # Every real call was grounded on a snapshot hash + snapshot claims.
        judge_calls = [c for c in calls if c[0] == "evidence_domain"]
        self.assertEqual(len(judge_calls), 1, "one professional batch, not four scorecards")
        for _kind, _role, kw in judge_calls:
            self.assertTrue(kw.get("snapshot_id"), "judge call had no snapshot_id")
            self.assertTrue(kw.get("snapshot_sha256"), "judge call had no snapshot hash")
            self.assertTrue(kw.get("claims"), "judge call carried no snapshot claims")

        # The judges scored the POST-correction snapshot (V2), whose content
        # carries the new claim and marks X withdrawn.
        v2 = load_snapshot(self.h.run.run_dir, version=2)
        v1 = load_snapshot(self.h.run.run_dir, version=1)
        self.assertEqual(v1["snapshot_sha256"], v2["previous_sha256"])
        slot = self.h.slot_of("claude")
        v2_claims = {claim["claim_id"]: claim for claim in v2["claims"]}
        self.assertEqual(v2_claims[f"{slot}:F-2"]["status"], "withdrawn")
        self.assertTrue(any(claim["status"] == "accepted" and claim["amount_decimal"] == "165.00"
                            for claim in v2["claims"]))
        for _kind, _role, kw in judge_calls:
            self.assertEqual(kw["snapshot_sha256"], v2["snapshot_sha256"])
        # V1 bytes are untouched by the correction.
        self.assertEqual(v1["snapshot_sha256"], load_snapshot(self.h.run.run_dir, version=1)["snapshot_sha256"])


class ScoreValidationTests(unittest.TestCase):
    """S08: a single accuracy number is not a legal score; NaN/bool/unknown are refused."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.h = _DeepRun(self.root)
        self.h.write_result("claude", [
            _finding("F-1", "C01 付款记录存在异常。",
                     [self.h.row_ref("r1")], amount="5000.00"),
        ])

    def tearDown(self):
        self.h.close()

    def _run_with_verdicts(self, override: dict | None = None):
        anchor = self.h.row("r1")

        class Evaluator:
            supports_challenges = True
            supports_correction = True
            supports_chief = True

            def __call__(self, *, role=None, kind="judge", **kw):
                if kind == "challenger":
                    return {"challenges": []}
                if kind == "correction":
                    return {"action": "none"}
                if kind == "chief":
                    return {"resolutions": [
                        {"dispute_id": d["dispute_id"], "resolution": "unresolved",
                         "reason": "no material dispute"} for d in kw.get("disputes") or []
                    ]}
                if kind == "evidence_domain":
                    verdict = {
                        "support": "supported", "sufficiency": "sufficient",
                        "supporting_refs": [anchor], "reason": "cited row supports it",
                    }
                    verdict.update(override or {})
                    return {"claims": [
                        {"claim_id": claim.get("claim_id"), **verdict}
                        for claim in kw.get("claims") or []
                    ]}
                raise AssertionError(kind)

        return run_deep_review(self.h.run.run_dir, judge_evaluator=Evaluator())

    def test_an_invalid_support_enum_is_refused(self):
        report = self._run_with_verdicts({"support": "probably"})
        self.assertFalse(report.completed)
        self.assertIn("unusable", (report.reason or "").lower())

    def test_a_missing_reason_is_refused(self):
        report = self._run_with_verdicts({"reason": ""})
        self.assertFalse(report.completed)
        self.assertIn("unusable", (report.reason or "").lower())

    def test_an_invalid_sufficiency_enum_is_refused(self):
        report = self._run_with_verdicts({"sufficiency": "maybe"})
        self.assertFalse(report.completed)
        self.assertIn("unusable", (report.reason or "").lower())

    def test_supported_and_sufficient_is_accepted_with_an_l3_l4_record(self):
        from arena.review.claims import latest_snapshot
        from arena.review.support import load_support

        report = self._run_with_verdicts()
        self.assertTrue(report.completed, report.reason)
        snapshot = latest_snapshot(self.h.run.run_dir)
        claim_id = next(iter(report.evidence_domain["claims"]))
        record = load_support(self.h.run.run_dir, claim_id, snapshot["snapshot_sha256"])
        self.assertEqual(record["support_status"], "supported")
        self.assertEqual(record["sufficiency_status"], "sufficient")
        self.assertEqual(record["evaluator_source"], "injected")

    def test_contradicted_claim_is_recorded_but_not_accepted(self):
        from arena.review.claims import latest_snapshot
        from arena.review.support import load_support

        report = self._run_with_verdicts({"support": "contradicted"})
        self.assertTrue(report.completed, report.reason)
        snapshot = latest_snapshot(self.h.run.run_dir)
        claim_id = next(iter(report.evidence_domain["claims"]))
        record = load_support(self.h.run.run_dir, claim_id, snapshot["snapshot_sha256"])
        self.assertEqual(record["support_status"], "contradicted")
        self.assertEqual(record["sufficiency_status"], "insufficient")


class DeliveryContentTests(unittest.TestCase):
    """S09: the delivery body carries real business content, from the V2 snapshot."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.h = _DeepRun(self.root)
        self.h.write_result("claude", [
            _finding("F-1", "C01/INV001 被重复支付，超出应付 5000.00 元。",
                     [self.h.row_ref("r1"), self.h.row_ref("r2")], amount="5000.00"),
            _finding("F-2", ERROR_CLAIM_X, [self.h.row_ref("r3")], amount="5000.00"),
        ])
        slot = self.h.slot_of("claude")
        snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        snapshot_v2(
            self.h.run.run_dir,
            withdrawn=[f"{slot}:F-2"],
            new_claims=[{
                "claim_id": f"{slot}:F-9",
                "statement": "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。",
                "amount_decimal": "165.00",
                "evidence_refs": [self.h.row_ref("r6")],
            }],
            rubric=build_rubric("Document"),
        )
        self.h.freeze_verdict_artifacts()
        self.context = RunContext(self.h.run.run_dir)

    def tearDown(self):
        self.h.close()

    def test_delivery_body_carries_statement_amount_and_evidence_not_just_ids(self):
        slot = self.h.slot_of("claude")
        create_decision(self.context, claim_id=f"{slot}:F-1", decision_type="accept",
                        reason="P001/P002 同票双付已核实")
        create_decision(self.context, claim_id=f"{slot}:F-9", decision_type="accept",
                        reason="C05 上限 5835 与 P006 6000 已核实")
        doc = build_delivery(self.context, delivery_id="d1", delivery_strategy="winner")
        body = json.dumps(doc, ensure_ascii=False)
        # Real business facts, not just claim ids + reasons.
        self.assertIn("5000.00", body)
        self.assertIn("165.00", body)
        self.assertIn("P001", body)
        self.assertIn("P006", body)
        included = [claim for claim in doc["claims"] if claim["status"] == "included"]
        self.assertEqual(len(included), 2)
        for claim in included:
            self.assertTrue(claim["statement"])
            self.assertTrue(claim["evidence_refs"])
            self.assertTrue(claim["period"] or claim["subject"] or claim["amount_decimal"])
        # The withdrawn error X never appears as a fact in the body.
        self.assertNotIn(ERROR_CLAIM_X, json.dumps(
            [claim for claim in doc["claims"] if claim["status"] == "included"], ensure_ascii=False))
        # The delivery is bound to the V2 snapshot it was built from.
        v2 = load_snapshot(self.h.run.run_dir, version=2)
        self.assertEqual(doc["snapshot_sha256"], v2["snapshot_sha256"])

    def test_markdown_body_quotes_the_grounded_source_text(self):
        """10 §5: the report body carries 证据及定位 — the actual source line, not
        just an anchor id. Without the excerpt a reader cannot tell which
        payment row the claim rests on."""
        slot = self.h.slot_of("claude")
        create_decision(self.context, claim_id=f"{slot}:F-1", decision_type="accept", reason="ok")
        create_decision(self.context, claim_id=f"{slot}:F-9", decision_type="accept", reason="ok")
        doc = build_delivery(self.context, delivery_id="d6", delivery_strategy="winner")
        md = (self.h.run.run_dir / "deliveries" / "d6" / f"v{doc['version']}.md").read_text()
        self.assertIn("P001", md, "the duplicate payment row is not quoted in the report body")
        self.assertIn("P002", md)
        self.assertIn("P006", md, "the over-cap payment row is not quoted in the report body")
        self.assertIn("5000.00", md)
        self.assertIn("165.00", md)
        # The statement is the fact; the operator note is labelled separately.
        self.assertIn("复核理由", md)
        # A retracted claim never becomes report text.
        self.assertNotIn(ERROR_CLAIM_X, md)

    def test_word_and_excel_render_the_real_values(self):
        slot = self.h.slot_of("claude")
        create_decision(self.context, claim_id=f"{slot}:F-1", decision_type="accept", reason="ok")
        doc = build_delivery(self.context, delivery_id="d2", delivery_strategy="winner")
        out = self.root / "exports"
        source = self.h.run.run_dir / "deliveries"
        word = export_delivery(doc, output_dir=out, fmt="word", source_dir=source)
        excel = export_delivery(doc, output_dir=out, fmt="excel", source_dir=source)
        import zipfile

        word_xml = zipfile.ZipFile(out / word["path"]).read("word/document.xml").decode()
        self.assertIn("5000.00", word_xml)
        self.assertIn("P001", word_xml)
        excel_xml = zipfile.ZipFile(out / excel["path"]).read("xl/worksheets/sheet1.xml").decode()
        self.assertIn("5000.00", excel_xml)
        # F3: the Office body is the BODY, not a dump of every record. A
        # withdrawn statement must not appear as a delivered row in any format.
        for rendered, fmt in ((word_xml, "word"), (excel_xml, "excel")):
            self.assertNotIn(ERROR_CLAIM_X, rendered,
                             f"{fmt} export rendered a retracted statement as a body row")

    def test_undecided_claims_are_not_rendered_as_facts_in_office_exports(self):
        """F3: neither an undecided claim nor an operator-accepted claim that the
        review RETRACTED may appear as a delivered fact.

        The Office exports used to iterate every claim in the document model, so
        a retracted statement appeared as a table row even though the Markdown
        body correctly omitted it — the same report said two different things
        depending on the file the reader opened.
        """
        slot = self.h.slot_of("claude")
        create_decision(self.context, claim_id=f"{slot}:F-1", decision_type="accept", reason="ok")
        # The operator accepted the error X; the review withdrew it. The
        # retraction wins, and it must win in EVERY format.
        create_decision(self.context, claim_id=f"{slot}:F-2", decision_type="accept",
                        reason="operator accepted the duplicate claim")
        doc = build_delivery(self.context, delivery_id="d7", delivery_strategy="winner")
        self.assertIn(f"{slot}:F-2", json.dumps(doc["review_log"], ensure_ascii=False))
        self.assertNotIn(
            f"{slot}:F-2",
            [claim["claim_id"] for claim in doc["body_claims"]],
            "a retracted claim entered the document body",
        )
        out = self.root / "exports7"
        source = self.h.run.run_dir / "deliveries"
        import zipfile

        word = export_delivery(doc, output_dir=out, fmt="word", source_dir=source)
        excel = export_delivery(doc, output_dir=out, fmt="excel", source_dir=source)
        pdf = export_delivery(doc, output_dir=out, fmt="pdf", source_dir=source)
        word_xml = zipfile.ZipFile(out / word["path"]).read("word/document.xml").decode()
        excel_xml = zipfile.ZipFile(out / excel["path"]).read("xl/worksheets/sheet1.xml").decode()
        # The PDF is a real text PDF; read its text layer, not the file as text.
        pdf_text = pdf_text_layer(out / pdf["path"])
        for rendered, fmt in ((word_xml, "word"), (excel_xml, "excel"), (pdf_text, "pdf")):
            self.assertNotIn(ERROR_CLAIM_X, rendered,
                             f"{fmt} export rendered a retracted statement as a body row")
        # The body really does carry the accepted claim, so this is not vacuous.
        self.assertIn("5000.00", word_xml)

    def test_rejected_and_withdrawn_claims_never_enter_the_body(self):
        slot = self.h.slot_of("claude")
        create_decision(self.context, claim_id=f"{slot}:F-1", decision_type="accept", reason="ok")
        create_decision(self.context, claim_id=f"{slot}:F-2", decision_type="accept",
                        reason="operator accepted the duplicate claim")
        doc = build_delivery(self.context, delivery_id="d3", delivery_strategy="winner")
        included = [claim for claim in doc["claims"] if claim["status"] == "included"]
        self.assertFalse([claim for claim in included if claim["claim_id"] == f"{slot}:F-2"],
                         "a withdrawn claim was resurrected into the delivery body")
        # It is still visible in the independent review log, not as a fact.
        self.assertIn(f"{slot}:F-2", json.dumps(doc["review_log"], ensure_ascii=False))


class ProductionCorrectionValidationTests(unittest.TestCase):
    """F1/F2 through the REAL validator, not a double that skips it.

    The V4 chain tests inject an evaluator object directly, so they never pass
    through ``_validate_correction`` — the layer where the production HTTP path
    used to strip a corrected claim down to its statement. These tests drive the
    validator itself, which is what ``HttpJudgeEvaluator`` calls on every live
    answer.
    """

    def test_validator_keeps_the_business_fields_of_a_new_claim(self):
        from arena.review.evaluators import _validate_correction

        out = _validate_correction({
            "action": "revise",
            "withdrawn_claims": ["A:F-2"],
            "new_claims": [{
                "statement": "C05 实际支付 6000.00 元，超出合同上限 165.00 元。",
                "amount_decimal": "165.00",
                "currency": "CNY",
                "subject": "C05",
                "period": "2025-04",
                "kind": "fact",
                "severity": "high",
                "confidence": 0.8,
                "recommendation": "追回超额部分",
                "evidence_refs": [{"anchor_id": "A1", "excerpt_or_value": "P006 实际支付 6000.00 元。"}],
            }],
            "rationale": "X 无支持",
        })
        claim = out["new_claims"][0]
        # Every business field survives the production validator.
        self.assertEqual(claim["amount_decimal"], "165.00")
        self.assertEqual(claim["currency"], "CNY")
        self.assertEqual(claim["subject"], "C05")
        self.assertEqual(claim["period"], "2025-04")
        self.assertEqual(claim["kind"], "fact")
        self.assertEqual(claim["severity"], "high")
        self.assertEqual(claim["recommendation"], "追回超额部分")
        # And the excerpt survives too — without it the V2 gate is vacuous.
        self.assertEqual(claim["evidence_refs"][0]["excerpt_or_value"], "P006 实际支付 6000.00 元。")

    def test_validator_rejects_a_non_decimal_amount_instead_of_guessing(self):
        from arena.review.evaluators import _validate_correction

        out = _validate_correction({
            "action": "revise",
            "new_claims": [{
                "statement": "x", "amount_decimal": "about 165",
                "evidence_refs": [{"anchor_id": "A1", "excerpt_or_value": "y"}],
            }],
        })
        self.assertIsNone(out["new_claims"][0]["amount_decimal"])

    def test_unverified_v1_claim_is_not_auto_accepted_in_v2(self):
        """F7: "not withdrawn" is not "verified".

        V2 flipped every non-withdrawn proposed claim to accepted without
        looking at its own verification, so a claim whose citation was
        deterministically rejected became accepted with no evidence and could be
        delivered once an operator accepted it.
        """
        from arena.review.claims import snapshot_v1, snapshot_v2

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp) / "run"
            (run_dir / "workers" / "claude").mkdir(parents=True)
            (run_dir / "evidence").mkdir(parents=True)
            (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
                "A1": {"file_id": "f1", "locator": "p1", "excerpt_or_value": "C03 单次付款 3800.00"},
            }))
            (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
                "files": [{"file_id": "f1", "parse_status": "parsed"}],
                "extractor_version": "1.0", "input_snapshot_id": "snap-1",
            }))
            (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
                "summary": "ok",
                "findings": [
                    # GOOD: the excerpt really is in the anchor.
                    {"finding_id": "F-1", "statement": "C03 单次付款 3800.00",
                     "evidence_refs": [{"anchor_id": "A1",
                                        "excerpt_or_value": "C03 单次付款 3800.00"}]},
                    # BAD: the anchor resolves but says something else.
                    {"finding_id": "F-2", "statement": "C03 被重复支付",
                     "evidence_refs": [{"anchor_id": "A1",
                                        "excerpt_or_value": "C03 被重复支付"}]},
                ],
            }))
            (run_dir / "task.md").write_text("# t\n")
            (run_dir / "manifest.json").write_text(json.dumps({
                "run_id": "run", "config": {},
                "workers": {"claude": {"status": "SUCCESS", "eligible": True,
                                       "current_attempt_id": "a-claude"}},
            }))
            # F10: a manifest flag alone no longer authorizes review — a real
            # run's stream must carry the freeze event for this attempt.
            from arena.runtime.events import append

            append(run_dir / "events.jsonl", "RESULT_FROZEN", {"attempt_id": "a-claude"},
                   idempotency_key="rf-a-claude", run_id="run")
            v1 = snapshot_v1(run_dir)
            by_id = {claim["claim_id"]: claim for claim in v1["claims"]}
            # The normalizer already rejected F-2's citation deterministically.
            self.assertTrue(by_id["A:F-2"]["rejected_refs"])
            self.assertEqual(by_id["A:F-2"]["evidence_refs"], [])
            self.assertTrue(by_id["A:F-1"]["evidence_refs"])

            snap2 = snapshot_v2(run_dir, withdrawn=[])
            v2 = {claim["claim_id"]: claim for claim in snap2["claims"]}
            self.assertEqual(v2["A:F-1"]["status"], "accepted")
            self.assertNotEqual(v2["A:F-2"]["status"], "accepted",
                                "an unverified claim was auto-accepted by V2")

    def test_bare_anchor_id_new_claim_is_refused_by_v2_itself(self):
        from arena.review.claims import snapshot_v1, snapshot_v2

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            run_dir = root / "run"
            (run_dir / "workers" / "claude").mkdir(parents=True)
            (run_dir / "evidence").mkdir(parents=True)
            (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
                "A1": {"file_id": "f1", "locator": "p1", "excerpt_or_value": "C03 单次付款 3800.00"},
            }))
            (run_dir / "evidence" / "manifest-summary.json").write_text(json.dumps({
                "files": [{"file_id": "f1", "parse_status": "parsed"}],
                "extractor_version": "1.0", "input_snapshot_id": "snap-1",
            }))
            (run_dir / "workers" / "claude" / "result.json").write_text(json.dumps({
                "summary": "ok",
                "findings": [{"finding_id": "F-1", "statement": "existing",
                              "evidence_refs": [{"anchor_id": "A1",
                                                 "excerpt_or_value": "C03 单次付款 3800.00"}]}],
            }))
            (run_dir / "task.md").write_text("# t\n")
            (run_dir / "manifest.json").write_text(json.dumps({
                "run_id": "run", "config": {},
                "workers": {"claude": {"status": "SUCCESS", "eligible": True,
                                       "current_attempt_id": "a-claude"}},
            }))
            from arena.runtime.events import append

            append(run_dir / "events.jsonl", "RESULT_FROZEN", {"attempt_id": "a-claude"},
                   idempotency_key="rf-a-claude", run_id="run")
            snapshot_v1(run_dir)
            snap2 = snapshot_v2(
                run_dir, withdrawn=[],
                new_claims=[{"claim_id": "A:F-9", "statement": "C03/INV003 被重复支付。",
                             "evidence_refs": [{"anchor_id": "A1"}]}],
            )
            by_id = {claim["claim_id"]: claim for claim in snap2["claims"]}
            # A bare id can only be compared with the anchor's own text, so it
            # must never be accepted as support for a NEW claim.
            self.assertNotEqual(by_id["A:F-9"]["status"], "accepted")
            self.assertIn("A:F-9", json.dumps(snap2["refused"], ensure_ascii=False))


class StrategySelectionTests(unittest.TestCase):
    """F6: the delivery strategy must SELECT claims, not just label them.

    RED (pre-fix code): ``_apply_strategy`` did not exist; ``delivery_strategy``
    was written into the record and the document header, and every accepted
    claim shipped in both "winner" and "fusion" deliveries. A reader of a
    "winner" report could not tell which candidate it came from, and a "fusion"
    report with four candidates repeating one claim printed it four times while
    claiming to be a synthesis.
    """

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.h = _DeepRun(self.root)
        # Slot A: the true duplicate-payment fact.
        self.h.write_result("claude", [
            _finding("F-1", "C01/INV001 被重复支付，超出应付 5000.00 元。",
                     [self.h.row_ref("r1"), self.h.row_ref("r2")], amount="5000.00"),
            _finding("F-3", "C03/INV003 单次支付 3800.00 元，未见异常。",
                     [self.h.row_ref("r4")], amount="3800.00"),
        ])
        # Slot B: a DIFFERENT claim the winner never made.
        self.h.write_result("codex", [
            _finding("F-2", "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。",
                     [self.h.row_ref("r6")], amount="165.00"),
        ])
        snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        self.h.freeze_verdict_artifacts(winner_slot=self.h.slot_of("claude"))
        self.context = RunContext(self.h.run.run_dir)
        for worker, finding in (("claude", "F-1"), ("claude", "F-3"), ("codex", "F-2")):
            create_decision(
                self.context,
                claim_id=f"{self.h.slot_of(worker)}:{finding}",
                decision_type="accept",
                reason="evidence verified",
            )

    def tearDown(self):
        self.h.close()

    def test_winner_delivers_only_the_winning_slot(self):
        winner_slot = self.h.slot_of("claude")
        doc = build_delivery(self.context, delivery_id="w1", delivery_strategy="winner")
        body_ids = [claim["claim_id"] for claim in doc["body_claims"]]
        self.assertTrue(body_ids)
        for claim_id in body_ids:
            self.assertEqual(
                claim_id.split(":", 1)[0], winner_slot,
                f"winner delivery carried {claim_id}, which is not the winning slot",
            )
        report = doc["strategy_report"]
        self.assertEqual(report["selection"], "winning_slot_only")
        self.assertEqual(report["winning_slot"], winner_slot)
        self.assertIn(f"{self.h.slot_of('codex')}:F-2", report["dropped"])
        # The dropped claim is still accounted for — in the review log, not lost.
        log = {entry["claim_id"]: entry["status"] for entry in doc["review_log"]}
        self.assertEqual(log[f"{self.h.slot_of('codex')}:F-2"], "excluded_by_strategy")
        # And the body really carries the winner's business facts.
        self.assertIn("5000.00", json.dumps(doc["body_claims"], ensure_ascii=False))

    def test_fusion_dedupes_the_same_claim_across_slots(self):
        """Four candidates repeating one claim must not produce four body rows.

        A dedicated fixture: slots are assigned from the frozen worker set, so
        the four candidates must all exist BEFORE the snapshot is materialised
        (adding a worker later re-letters the slots and would silently point
        every decision at a claim id the snapshot never contained).
        """
        h = _DeepRun(Path(tempfile.mkdtemp()))
        try:
            duplicate = "C01/INV001 被重复支付，超出应付 5000.00 元。"
            overcap = "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。"
            for worker in ("claude", "codex", "agy", "opencode"):
                h.write_result(worker, [
                    _finding("F-1", duplicate, [h.row_ref("r1"), h.row_ref("r2")], amount="5000.00"),
                    _finding("F-2", overcap, [h.row_ref("r6")], amount="165.00"),
                ])
            snapshot_v1(h.run.run_dir, rubric=build_rubric("Document"))
            h.freeze_verdict_artifacts(winner_slot=h.slot_of("claude"))
            context = RunContext(h.run.run_dir)
            for worker in ("claude", "codex", "agy", "opencode"):
                for finding in ("F-1", "F-2"):
                    create_decision(
                        context,
                        claim_id=f"{h.slot_of(worker)}:{finding}",
                        decision_type="accept",
                        reason="evidence verified",
                    )
            doc = build_delivery(context, delivery_id="f1", delivery_strategy="fusion")
            statements = [claim.get("statement") for claim in doc["body_claims"]]
            self.assertEqual(
                len(statements), 2,
                f"fusion delivered {len(statements)} rows for 2 distinct claims: {statements}",
            )
            self.assertEqual(len([s for s in statements if s == duplicate]), 1)
            merged = doc["strategy_report"]["merged_groups"]
            self.assertTrue(merged, "fusion merged nothing — the grouping never ran")
            group = next(item for item in merged if item["kept"] == f"{h.slot_of('claude')}:F-1")
            self.assertEqual(len(group["merged"]), 3, group)
            row = next(
                claim for claim in doc["body_claims"] if claim["claim_id"] == group["kept"]
            )
            self.assertEqual(
                sorted(row["corroborated_by"]),
                sorted(h.slot_of(worker) for worker in ("codex", "agy", "opencode")),
                "the merged row does not name its corroboration",
            )
            # Every other candidate's copy is excluded WITH a strategy reason,
            # not silently dropped and not reported as an operator rejection.
            excluded = [
                claim for claim in doc["claims"] if claim["claim_id"] in group["merged"]
            ]
            self.assertEqual(len(excluded), 3)
            for claim in excluded:
                self.assertEqual(claim["status"], "excluded")
                self.assertEqual(claim["exclusion_reason"], "strategy")
            # The corroboration is visible in the rendered body, not only in JSON.
            md = (h.run.run_dir / "deliveries" / "f1" / f"v{doc['version']}.md").read_text()
            self.assertIn("其他候选的相同主张", md)
        finally:
            h.close()

    def test_fusion_states_honestly_when_it_adds_nothing_beyond_the_winner(self):
        """10 §5: 融合无额外有效贡献可与 Winner 相同但要如实说明."""
        # Make every accepted claim belong to the winning slot: fusion then adds
        # nothing, and the report must say so rather than imply a synthesis.
        self.h.freeze_verdict_artifacts(winner_slot=self.h.slot_of("codex"))
        create_decision(
            self.context,
            claim_id=f"{self.h.slot_of('claude')}:F-1",
            decision_type="reject",
            reason="not delivered in this comparison",
        )
        create_decision(
            self.context,
            claim_id=f"{self.h.slot_of('claude')}:F-3",
            decision_type="reject",
            reason="not delivered in this comparison",
        )
        doc = build_delivery(self.context, delivery_id="f2", delivery_strategy="fusion")
        report = doc["strategy_report"]
        self.assertFalse(report["adds_beyond_winner"])
        self.assertEqual(report["added_beyond_winner"], [])
        md = (self.h.run.run_dir / "deliveries" / "f2" / f"v{doc['version']}.md").read_text()
        self.assertIn("无（融合内容与胜出者相同，如实说明）", md)

    def test_winner_strategy_refuses_without_a_frozen_winner(self):
        """A "winner" report with no frozen winner would silently be "everything"."""
        scorecard = self.h.run.run_dir / "judge" / "scorecard.json"
        scorecard.write_text(json.dumps({"accuracy": 80}))
        with self.assertRaises(RuntimeError) as caught:
            build_delivery(self.context, delivery_id="w2", delivery_strategy="winner")
        self.assertIn("DELIVERY_STRATEGY_UNRESOLVED", str(caught.exception))
        self.assertFalse((self.h.run.run_dir / "deliveries" / "w2").exists())

    def test_a_review_established_claim_travels_with_the_winner(self):
        """The review's own verified correction belongs to no candidate slot.

        12 §B: the correction ADDS Y=O2 (C05 over-cap) after the candidates
        failed to find it. Dropping it because "no candidate slot owns it" would
        delete the most valuable fact in the report.
        """
        from arena.review.claims import CORRECTION_SLOT, snapshot_v2

        snapshot_v2(
            self.h.run.run_dir,
            withdrawn=[],
            new_claims=[{
                "claim_id": f"{CORRECTION_SLOT}:NEW-1",
                "statement": "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。",
                "amount_decimal": "165.00",
                "evidence_refs": [self.h.row_ref("r6")],
            }],
            rubric=build_rubric("Document"),
        )
        create_decision(
            self.context,
            claim_id=f"{CORRECTION_SLOT}:NEW-1",
            decision_type="accept",
            reason="review verified the over-cap payment",
        )
        self.h.record_fixture_support()
        doc = build_delivery(self.context, delivery_id="w3", delivery_strategy="winner")
        body_ids = [claim["claim_id"] for claim in doc["body_claims"]]
        self.assertIn(f"{CORRECTION_SLOT}:NEW-1", body_ids)
        self.assertEqual(
            doc["strategy_report"]["review_correction_claims"],
            [f"{CORRECTION_SLOT}:NEW-1"],
        )
        md = (self.h.run.run_dir / "deliveries" / "w3" / f"v{doc['version']}.md").read_text()
        self.assertIn("165.00", md)
        # It is NOT attributed to the winning candidate in the body label.
        row = next(claim for claim in doc["body_claims"] if claim["claim_id"] == f"{CORRECTION_SLOT}:NEW-1")
        self.assertEqual(row["strategy_basis"], "review_correction")


class DeliveryEvidenceTraceTests(unittest.TestCase):
    """F16: ``validate_delivery`` promised the claim's evidence resolves; it
    only ever re-read the decision's ``source_hashes``."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.h = _DeepRun(self.root)
        self.h.write_result("claude", [
            _finding("F-1", "C01/INV001 被重复支付，超出应付 5000.00 元。",
                     [self.h.row_ref("r1"), self.h.row_ref("r2")], amount="5000.00"),
        ])
        snapshot_v1(self.h.run.run_dir, rubric=build_rubric("Document"))
        self.h.freeze_verdict_artifacts(winner_slot=self.h.slot_of("claude"))
        self.context = RunContext(self.h.run.run_dir)
        create_decision(
            self.context,
            claim_id=f"{self.h.slot_of('claude')}:F-1",
            decision_type="accept",
            reason="verified",
        )

    def tearDown(self):
        self.h.close()

    def test_a_body_row_quoting_text_the_anchor_lacks_fails_validation(self):
        from arena.delivery.validation import validate_delivery

        doc = build_delivery(self.context, delivery_id="v1", delivery_strategy="winner")
        self.assertTrue(doc["validation"]["valid"], doc["validation"]["problems"])
        # Tamper with the delivered document: the row now quotes a sentence the
        # anchored row never contained.
        doc["body_claims"][0]["evidence_refs"][0]["excerpt"] = "P001 与 P002 合计支付 9999.00 元"
        result = validate_delivery(self.context, doc)
        self.assertFalse(result["valid"])
        self.assertTrue(
            any("does not contain" in problem for problem in result["problems"]),
            result["problems"],
        )

    def test_a_body_row_citing_an_unknown_anchor_fails_validation(self):
        from arena.delivery.validation import validate_delivery

        doc = build_delivery(self.context, delivery_id="v2", delivery_strategy="winner")
        doc["body_claims"][0]["evidence_refs"] = [
            {"anchor_id": "A-does-not-exist", "excerpt": "anything"}
        ]
        result = validate_delivery(self.context, doc)
        self.assertFalse(result["valid"])
        self.assertTrue(any("does not resolve" in problem for problem in result["problems"]))

    def test_an_unverified_claim_accepted_by_the_operator_is_not_a_fact(self):
        """F7/F16: accept is a decision about a verified claim, not verification."""
        from arena.delivery.validation import validate_delivery

        # Rewrite the snapshot so the accepted claim's citations were rejected.
        path = self.h.run.run_dir / "review" / "claims" / "v1.json"
        snapshot = json.loads(path.read_text())
        claim = snapshot["claims"][0]
        claim["rejected_refs"] = claim.pop("evidence_refs")
        claim["status"] = "unresolved"
        path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        # The stored hash no longer matches, so the delivery must refuse to read
        # the tampered snapshot at all — that is the stronger, correct outcome.
        with self.assertRaises(RuntimeError):
            build_delivery(self.context, delivery_id="v3", delivery_strategy="winner")


if __name__ == "__main__":
    unittest.main()
