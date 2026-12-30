"""RC03 RED-GREEN: authoritative events, immutable artifacts, delivery ordering.

On 5708fa4 a torn tail could be truncated before an idempotent replay returned
without a RECOVERY_RECORDED event, lifecycle read state and seq in separate
critical sections, snapshots/baselines/deliveries were consumed from files that
only self-hashed, decisions were projected before their event, and a new DRAFT
superseded the last READY version before it existed.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from arena.delivery.export import ExportError, export_delivery
from arena.delivery.version import (
    DeliveryError,
    RunContext,
    create_decision,
    create_delivery_version,
    current_decision_version,
    delivery_version_record,
    mark_delivery_ready,
)
from arena.manifest import create_run
from arena.review.baseline import freeze_baseline, load_baseline
from arena.review.claims import ClaimSnapshotError, load_snapshot, snapshot_v1
from arena.review.rubric import build_rubric
from arena.runtime import lifecycle
from arena.runtime import state as state_machine
from arena.runtime.events import append, replay


class Rc03EventTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run = create_run(Path(self.tmp.name), task_sha256="a" * 64, workspace_type="Document")
        self.stream = lifecycle.run_stream(self.run)

    def tearDown(self):
        self.tmp.cleanup()

    def test_torn_tail_recovery_is_durable_even_on_idempotent_replay(self):
        first = append(
            self.stream, "USAGE_RECORDED", {"n": 1}, idempotency_key="k1",
            stream_id=self.run.manifest["run_id"], run_id=self.run.manifest["run_id"],
        )
        with self.stream.open("ab") as handle:
            handle.write(b'{"partial":')
        second = append(
            self.stream, "USAGE_RECORDED", {"n": 1}, idempotency_key="k1",
            stream_id=self.run.manifest["run_id"], run_id=self.run.manifest["run_id"],
        )
        self.assertEqual(second.seq, first.seq, "the idempotent replay returned the original")
        events = replay(self.stream)
        recovery = [event for event in events if event.event["kind"] == "RECOVERY_RECORDED"]
        self.assertEqual(len(recovery), 1, "recovery must be durable even when the mutation replays")
        self.assertEqual(recovery[0].seq, first.seq + 1)

    def test_corrupt_complete_line_is_not_truncated_as_a_torn_tail(self):
        append(
            self.stream, "USAGE_RECORDED", {"n": 1}, idempotency_key="k1",
            stream_id=self.run.manifest["run_id"], run_id=self.run.manifest["run_id"],
        )
        raw = self.stream.read_bytes()
        self.stream.write_bytes(raw.replace(b'"n":1', b'"n":9', 1) + b'{"torn":')
        damaged = self.stream.read_bytes()
        with self.assertRaises(Exception):
            append(
                self.stream, "USAGE_RECORDED", {"n": 2}, idempotency_key="k2",
                stream_id=self.run.manifest["run_id"], run_id=self.run.manifest["run_id"],
            )
        self.assertEqual(self.stream.read_bytes(), damaged,
                         "a corrupt complete line must fail closed without truncating anything")

    def test_transition_reads_state_and_seq_in_one_transaction(self):
        # Deterministic stale-read race: the concurrent writer's authoritative
        # PREFLIGHT event is already committed, while the cached state function
        # still returns CREATED. The transition must refuse to append a second
        # PREFLIGHT. (A real thread here deadlocks against the same stream lock
        # the fix relies on, so the committed event is the honest simulation.)
        def fake_canonical(_run):
            return "CREATED"

        lifecycle.append_run_event(
            self.run, "RUN_STATE_CHANGED",
            {"from": "CREATED", "to": "PREFLIGHT", "reason": "concurrent"},
            key="state-concurrent",
        )
        with mock.patch.object(lifecycle, "canonical_state", fake_canonical):
            with self.assertRaises(Exception):
                lifecycle.transition_run(self.run, "PREFLIGHT", reason="stale")
        transitions = [
            event.event["payload"].get("to")
            for event in replay(self.stream)
            if event.event["kind"] == "RUN_STATE_CHANGED"
        ]
        self.assertEqual(transitions.count("PREFLIGHT"), 1,
                         "a stale state read must not append a second PREFLIGHT")


class Rc03ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _snapshot(self):
        evidence = self.run_dir / "evidence"
        evidence.mkdir(parents=True)
        (evidence / "anchors.json").write_text(json.dumps({
            "A1": {
                "anchor_id": "A1",
                "file_id": "F1",
                "content_hash": "1" * 64,
                "excerpt_or_value": "Payment due within 30 days.",
                "locator_payload": {"path": "notes.md", "kind": "md"},
            }
        }))
        worker = self.run_dir / "workers" / "claude"
        worker.mkdir(parents=True)
        (worker / "result.json").write_text(json.dumps({"findings": [
            {"claim_id": "c1", "statement": "Payment is due within 30 days.",
             "evidence_refs": [{"anchor_id": "A1",
                                "excerpt_or_value": "Payment due within 30 days."}]},
        ]}))
        return snapshot_v1(self.run_dir)

    def test_snapshot_rewritten_with_a_recomputed_hash_is_still_refused(self):
        snapshot = self._snapshot()
        path = self.run_dir / "review" / "claims" / "v1.json"
        rewritten = json.loads(path.read_text())
        rewritten["claims"][0]["statement"] = "REWRITTEN"
        from arena.review.claims import _content_hash

        rewritten["snapshot_sha256"] = _content_hash(rewritten)
        path.write_text(json.dumps(rewritten, indent=2, sort_keys=True) + "\n")
        with self.assertRaises(ClaimSnapshotError):
            load_snapshot(self.run_dir, version=1)
        self.assertEqual(snapshot["version"], 1)

    def test_orphan_snapshot_without_completion_event_is_refused(self):
        path = self.run_dir / "review" / "claims" / "v1.json"
        path.parent.mkdir(parents=True)
        from arena.review.claims import _content_hash

        orphan = {"version": 1, "claims": [], "refused": []}
        orphan["snapshot_sha256"] = _content_hash(orphan)
        path.write_text(json.dumps(orphan))
        (self.run_dir / "events.jsonl").write_text("")
        with self.assertRaises(ClaimSnapshotError):
            load_snapshot(self.run_dir, version=1)

    def test_baseline_file_must_match_its_frozen_event(self):
        freeze_baseline(self.run_dir, rubric=build_rubric("Document"), task_hash="t" * 64)
        path = self.run_dir / "review" / "baseline" / "baseline.json"
        data = json.loads(path.read_text())
        data["content_status"] = "tampered"
        path.write_text(json.dumps(data))
        with self.assertRaises(RuntimeError):
            load_baseline(self.run_dir)

    def test_decision_survives_a_lost_projection(self):
        context = RunContext(self.run_dir)
        decision = create_decision(
            context, claim_id="c1", decision_type="accept", reason="ok"
        )
        context.decisions_path.unlink()
        decisions = context.load_decisions()
        self.assertEqual(len(decisions), 1)
        self.assertEqual(decisions[0]["decision_id"], decision["decision_id"])
        self.assertEqual(current_decision_version(context, "c1"), 1)
        create_decision(
            context, claim_id="c1", decision_type="amend", reason="later", base_version=1
        )
        self.assertEqual(current_decision_version(context, "c1"), 2)


class Rc03DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name)
        self.context = RunContext(self.run_dir)
        self.deliveries = self.run_dir / "deliveries"

    def tearDown(self):
        self.tmp.cleanup()

    def _ready(self, delivery_id: str, version: int, text: str) -> dict:
        directory = self.deliveries / delivery_id
        directory.mkdir(parents=True, exist_ok=True)
        # LF on every platform: the hashes below are of `text`, and Windows
        # text mode would write CRLF.
        (directory / f"v{version}.json").write_text(text, newline="\n")
        (directory / f"v{version}.md").write_text(text, newline="\n")
        return mark_delivery_ready(
            self.context, delivery_id=delivery_id, version=version,
            artifact_hashes={
                "json_file_sha256": __import__("hashlib").sha256(text.encode()).hexdigest(),
                "md_file_sha256": __import__("hashlib").sha256(text.encode()).hexdigest(),
            },
            validation={"valid": True, "problems": [], "unresolved": []},
        )

    def test_a_new_draft_does_not_supersede_the_last_ready_version(self):
        create_delivery_version(self.context, delivery_id="d", strategy="winner")
        self._ready("d", 1, '{"delivery_id":"d","version":1}\n')
        self.assertEqual(
            delivery_version_record(self.context, delivery_id="d", version=1)["state"], "READY"
        )
        create_delivery_version(self.context, delivery_id="d", strategy="winner")
        # The failed/unfinished v2 must not even write a supersede marker.
        self.assertFalse((self.deliveries / "d-v1-superseded.json").exists())
        # The unfinished v2 leaves v1 READY and exportable.
        self.assertEqual(
            delivery_version_record(self.context, delivery_id="d", version=1)["state"], "READY"
        )
        self.assertEqual(
            delivery_version_record(self.context, delivery_id="d", version=2)["state"], "DRAFT"
        )

    def test_ready_v2_supersedes_v1_and_v1_export_is_refused(self):
        create_delivery_version(self.context, delivery_id="d", strategy="winner")
        self._ready("d", 1, '{"delivery_id":"d","version":1}\n')
        create_delivery_version(self.context, delivery_id="d", strategy="winner")
        self._ready("d", 2, '{"delivery_id":"d","version":2}\n')
        self.assertEqual(
            delivery_version_record(self.context, delivery_id="d", version=1)["state"],
            "SUPERSEDED",
        )
        with self.assertRaises(ExportError):
            export_delivery(
                {"delivery_id": "d", "version": 1},
                output_dir=self.deliveries / "exports",
                fmt="json",
                source_dir=self.deliveries,
            )

    def test_ready_is_idempotent_only_for_the_same_content(self):
        create_delivery_version(self.context, delivery_id="d", strategy="winner")
        first = self._ready("d", 1, '{"delivery_id":"d","version":1}\n')
        second = self._ready("d", 1, '{"delivery_id":"d","version":1}\n')
        self.assertEqual(first["artifact_hashes"], second["artifact_hashes"])
        with self.assertRaises(DeliveryError):
            mark_delivery_ready(
                self.context, delivery_id="d", version=1,
                artifact_hashes={"json_file_sha256": "0" * 64, "md_file_sha256": "0" * 64},
                validation={"valid": True, "problems": [], "unresolved": []},
            )

    def test_rewritten_record_is_refused(self):
        create_delivery_version(self.context, delivery_id="d", strategy="winner")
        self._ready("d", 1, '{"delivery_id":"d","version":1}\n')
        path = self.deliveries / "d-v1.json"
        record = json.loads(path.read_text())
        record["state"] = "DRAFT"
        path.write_text(json.dumps(record))
        with self.assertRaises(DeliveryError):
            delivery_version_record(self.context, delivery_id="d", version=1)


if __name__ == "__main__":
    unittest.main()
