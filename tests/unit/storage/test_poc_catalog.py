"""P02 PoC: catalog registry, tombstones, unregistered leftovers, Quick rotation, intents."""
import unittest
import tempfile
from pathlib import Path

from arena.runtime import attempts
from arena.runtime.events import append, replay
from arena.storage import catalog


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.catalog = catalog.catalog_path(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def seed_run(self, run_id: str, hash_value: str = "c" * 64) -> None:
        stream = self.root / "runs" / run_id / "events.jsonl"
        stream.parent.mkdir(parents=True)
        append(
            stream, "RUN_CREATED", {"task_hash": hash_value},
            idempotency_key=f"create-{run_id}", stream_id=run_id, run_id=run_id,
        )
        append(
            stream, "INPUT_FROZEN", {"workspace_type": "Document"},
            idempotency_key=f"input-{run_id}", stream_id=run_id, run_id=run_id,
        )

    def registered(self, run_id: str, create_key: str, path: str = "runs/run-1"):
        initial_hash = replay(self.root / "runs" / run_id / "events.jsonl")[0].event["sha256"]
        return catalog.register_run(
            self.root, run_id, create_key=create_key, initial_event_hash=initial_hash,
            controlled_path=path,
        )

    def test_register_idempotent_same_key(self):
        self.seed_run("run-1")
        first = self.registered("run-1", "k1")
        second = self.registered("run-1", "k1")
        self.assertEqual(first.seq, second.seq)
        self.assertEqual(catalog.discover_runs(self.root), ["run-1"])

    def test_register_conflict_different_key(self):
        self.seed_run("run-1")
        self.registered("run-1", "k1")
        with self.assertRaises(catalog.RegistrationConflict):
            self.registered("run-1", "k2")

    def test_unregistered_leftover_never_scheduled(self):
        leftover = self.root / "runs" / "orphan"
        leftover.mkdir(parents=True)
        (leftover / "events.jsonl").write_text("")  # file exists, no catalog event
        self.assertEqual(catalog.discover_runs(self.root), [])

    def test_tombstone_excludes_from_discovery(self):
        self.seed_run("run-1")
        self.registered("run-1", "k1")
        catalog.tombstone_run(self.root, "run-1", "operator delete")
        self.assertEqual(catalog.discover_runs(self.root), [])

    def test_tombstone_unknown_run_rejected(self):
        with self.assertRaises(catalog.RegistrationError):
            catalog.tombstone_run(self.root, "ghost", "nope")

    def test_tombstoned_run_cannot_be_re_registered(self):
        self.seed_run("run-1")
        self.registered("run-1", "k1")
        tombstone = catalog.tombstone_run(self.root, "run-1", "operator delete")
        registration_hash = replay(self.catalog)[0].event["sha256"]
        self.assertEqual(tombstone.payload["registration_hash"], registration_hash)
        with self.assertRaises(catalog.RegistrationError):
            self.registered("run-1", "k2")
        self.assertEqual(catalog.discover_runs(self.root), [])

    def test_initial_event_hash_is_verified(self):
        self.seed_run("run-1")
        with self.assertRaises(catalog.RegistrationError):
            catalog.register_run(
                self.root, "run-1", create_key="k1", initial_event_hash="0" * 64,
                controlled_path="runs/run-1",
            )
        self.assertEqual(catalog.discover_runs(self.root), [])

    def test_invalid_run_id_rejected(self):
        self.seed_run("run-1")
        initial_hash = replay(self.root / "runs" / "run-1" / "events.jsonl")[0].event["sha256"]
        for bad in ["../run-1", "run/1", "", "-bad", "a" * 200]:
            with self.assertRaises(catalog.RegistrationError):
                catalog.register_run(
                    self.root, bad, create_key="k-id", initial_event_hash=initial_hash,
                    controlled_path="runs/run-1",
                )

    def test_controlled_path_escape_rejected(self):
        self.seed_run("run-1")
        for bad in ["../outside", "runs/../../outside", "/abs/run", "runs/run-1/../other"]:
            with self.assertRaises(catalog.RegistrationError):
                initial_hash = replay(self.root / "runs" / "run-1" / "events.jsonl")[0].event["sha256"]
                catalog.register_run(
                    self.root, "run-1", create_key="k-path", initial_event_hash=initial_hash,
                    controlled_path=bad,
                )

    def test_symlink_escape_rejected(self):
        outside = Path(self.tmp.name + "-outside")
        outside.mkdir()
        try:
            (outside / "events.jsonl").write_text("")
            try:
                (self.root / "link").symlink_to(outside)
            except OSError:
                self.skipTest("symlink creation requires privileges on this platform")
            with self.assertRaises(catalog.RegistrationError):
                catalog.register_run(
                    self.root, "run-1", create_key="k-link", initial_event_hash="0" * 64,
                    controlled_path="link",
                )
        finally:
            (outside / "events.jsonl").unlink(missing_ok=True)
            outside.rmdir()

    def test_quick_rotation_allocation_idempotent(self):
        first = catalog.quick_rotation_allocation(self.root, ["claude", "codex"])
        second = catalog.quick_rotation_allocation(
            self.root, ["codex", "claude"], allocation_key=first.event["idempotency_key"]
        )
        self.assertEqual(first.seq, second.seq)
        self.assertEqual(sorted(first.payload["worker_pair"]), ["claude", "codex"])
        self.assertEqual(first.payload["allocation_key"], first.event["idempotency_key"])


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.stream = Path(self.tmp.name) / "run.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def test_intent_without_result_is_unknown_never_resend(self):
        intent = attempts.record_intent(
            self.stream,
            operation_kind="cli_spawn",
            target="claude",
            attempt="A/1",
            request_hash="d" * 64,
        )
        # Simulate crash: no EXTERNAL_RESULT committed.
        outcome = attempts.intent_outcome(self.stream, intent["operation_id"])
        self.assertFalse(outcome["known"])
        self.assertEqual(outcome["run_state"], "INTERRUPTED_UNKNOWN")
        self.assertEqual(outcome["action"], "do_not_resend")

    def test_intent_with_result_is_known(self):
        intent = attempts.record_intent(
            self.stream,
            operation_kind="cli_spawn",
            target="claude",
            attempt="A/1",
            request_hash="d" * 64,
        )
        attempts.record_result(self.stream, intent["operation_id"], observed={}, status="SUCCEEDED")
        outcome = attempts.intent_outcome(self.stream, intent["operation_id"])
        self.assertTrue(outcome["known"])
        self.assertEqual(outcome["status"], "SUCCEEDED")


if __name__ == "__main__":
    unittest.main()
