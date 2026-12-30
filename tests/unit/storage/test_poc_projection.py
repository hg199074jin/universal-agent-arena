"""P02 PoC: SQLite derived index rebuild equivalence (R14)."""
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from arena.runtime.events import append, replay
from arena.storage import catalog, projection


class ProjectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.db = self.root / "index.db"

    def tearDown(self):
        self.tmp.cleanup()

    def seed_registered_run(self, run_id: str, state: str, workspace: str):
        stream = self.root / "runs" / run_id / "events.jsonl"
        stream.parent.mkdir(parents=True)
        append(
            stream, "RUN_CREATED", {"task_hash": "e" * 64},
            idempotency_key=f"create-{run_id}", stream_id=run_id, run_id=run_id,
        )
        append(
            stream,
            "INPUT_FROZEN",
            {"workspace_type": workspace},
            idempotency_key=f"input-{run_id}",
            stream_id=run_id,
            run_id=run_id,
        )
        append(
            stream,
            "RUN_STATE_CHANGED",
            {"from": "INPUT_FROZEN", "to": state},
            idempotency_key=f"state-{run_id}",
            stream_id=run_id,
            run_id=run_id,
        )
        initial_hash = replay(stream)[0].event["sha256"]
        catalog.register_run(
            self.root,
            run_id,
            create_key=f"key-{run_id}",
            initial_event_hash=initial_hash,
            controlled_path=f"runs/{run_id}",
        )

    def test_rebuild_equivalent_after_db_deletion(self):
        self.seed_registered_run("run-1", "VERDICT_FROZEN", "Document")
        self.seed_registered_run("run-2", "RUNNING", "Build")
        catalog.tombstone_run(self.root, "run-2", "operator delete")
        first = projection.rebuild_index(self.root, self.db)
        snapshot = projection.indexed_runs(self.db)
        self.assertEqual(
            [(row["run_id"], row["run_state"], row["workspace_type"], row["last_seq"]) for row in snapshot],
            [("run-1", "VERDICT_FROZEN", "Document", 3)],
        )
        # Simulate catastrophic index loss + tampering: delete DB entirely.
        self.db.unlink()
        self.assertEqual(projection.index_state(self.db), "MISSING")
        rebuilt = projection.rebuild_index(self.root, self.db)
        self.assertEqual(rebuilt["registered_runs"], ["run-1"])
        self.assertEqual(projection.indexed_runs(self.db), snapshot)

    def test_rebuild_is_idempotent(self):
        # F07: rebuilding twice from the same event log yields identical
        # content — no duplicates, no drift, safe to re-run after crashes.
        self.seed_registered_run("run-1", "VERDICT_FROZEN", "Document")
        self.seed_registered_run("run-2", "RUNNING", "Build")
        first = projection.rebuild_index(self.root, self.db)
        second = projection.rebuild_index(self.root, self.db)
        self.assertEqual(first["registered_runs"], second["registered_runs"])
        rows_first = projection.indexed_runs(self.db)
        projection.rebuild_index(self.root, self.db)
        rows_third = projection.indexed_runs(self.db)
        self.assertEqual(
            [(row["run_id"], row["run_state"], row["workspace_type"], row["last_seq"]) for row in rows_first],
            [(row["run_id"], row["run_state"], row["workspace_type"], row["last_seq"]) for row in rows_third],
        )
        self.assertEqual(len(rows_first), 2)  # no duplicate rows from re-runs

    def test_stale_schema_rebuilds(self):
        self.seed_registered_run("run-1", "COMPLETED", "Document")
        projection.rebuild_index(self.root, self.db)
        connection = sqlite3.connect(self.db)
        connection.execute("UPDATE index_meta SET value='999' WHERE key='index_schema_version'")
        connection.commit()
        connection.close()
        self.assertEqual(projection.index_state(self.db), "STALE")
        projection.rebuild_index(self.root, self.db)
        self.assertEqual(projection.index_state(self.db), "OK")

    def test_missing_index_is_not_empty_history(self):
        self.seed_registered_run("run-1", "COMPLETED", "Document")
        with self.assertRaises(projection.IndexRebuildError):
            projection.indexed_runs(self.db)

    def test_rebuild_marker_reports_rebuilding(self):
        self.seed_registered_run("run-1", "COMPLETED", "Document")
        projection.rebuild_index(self.root, self.db)
        marker = projection._marker(self.db)
        marker.write_text("{}")
        self.assertEqual(projection.index_state(self.db), "INDEX_REBUILDING")
        with self.assertRaises(projection.IndexRebuildError):
            projection.indexed_runs(self.db)
        # A subsequent rebuild clears the marker and produces a queryable index.
        projection.rebuild_index(self.root, self.db)
        self.assertEqual(projection.index_state(self.db), "OK")
        self.assertEqual([row["run_id"] for row in projection.indexed_runs(self.db)], ["run-1"])

    def test_corrupt_db_reports_stale(self):
        self.seed_registered_run("run-1", "COMPLETED", "Document")
        projection.rebuild_index(self.root, self.db)
        self.db.write_bytes(b"this is not a sqlite database")
        self.assertEqual(projection.index_state(self.db), "STALE")
        with self.assertRaises(projection.IndexRebuildError):
            projection.indexed_runs(self.db)
        projection.rebuild_index(self.root, self.db)
        self.assertEqual(projection.index_state(self.db), "OK")

    def test_rebuild_serializes_with_readers(self):
        self.seed_registered_run("run-1", "COMPLETED", "Document")
        projection.rebuild_index(self.root, self.db)
        from arena.runtime.locks import StreamWriteLock

        entered = []

        def rebuild():
            projection.rebuild_index(self.root, self.db)
            entered.append(True)

        with StreamWriteLock(self.db, timeout=5):  # simulate an active projector holding the index
            worker = __import__("threading").Thread(target=rebuild)
            worker.start()
            time.sleep(0.2)
            self.assertFalse(entered)
        worker.join(timeout=10)
        self.assertTrue(entered)
        self.assertEqual(projection.index_state(self.db), "OK")


if __name__ == "__main__":
    unittest.main()
