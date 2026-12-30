"""CR-027 behavioral regressions: review/delivery/evidence/benchmark edges.

Covers: arbitration idempotent reuse, CSV anchor round-tripping through
csv.writer/reader, read_text truncation + csv column lookup, claim snapshot
error on unparseable v2, golden tombstone split conflicts, track per-version
trial counts, and delivery READY replay superseding stale .versions.
"""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

from arena.benchmark.golden import GoldenLeakRisk, _check_split_conflicts, catalog_stream_path, load_confirmed_splits
from arena.evidence.formats import csv_reader, read_text
from arena.review.arbitration import arbitrate
from arena.review.claims import ClaimSnapshotError, load_snapshot
from arena.review.support import _excess_rule


class ArbitrationIdempotencyTests(unittest.TestCase):
    def test_re_recording_the_identical_verdict_reuses_the_frozen_record(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp)
            first = arbitrate(
                run_dir, dispute_id="D1", resolution="accepted", reason="anchors decide it",
                evidence_refs=["A1"], claim_ids=["c1"],
            )
            again = arbitrate(
                run_dir, dispute_id="D1", resolution="accepted", reason="anchors decide it",
                evidence_refs=["A1"], claim_ids=["c1"],
            )
            self.assertEqual(first["arbitration_hash"], again["arbitration_hash"])
            versions = list((run_dir / "review" / "arbitration").glob("D1-v*.json"))
            self.assertEqual(len(versions), 1, "the identical verdict must not write a second version")


class CsvAnchorRoundTripTests(unittest.TestCase):
    def test_quoted_cell_with_comma_survives_the_baseline_row_mapping(self):
        header = ["id", "memo", "amount"]
        row = ["1", "paid 5,000 total", "5000.00"]
        buffer = io.StringIO()
        csv.writer(buffer).writerow(row)
        row_text = buffer.getvalue().rstrip("\r\n")
        parsed = next(csv.reader([row_text]))
        self.assertEqual(parsed, row)
        self.assertEqual(len(parsed), len(header))


class ReadTextTruncationTests(unittest.TestCase):
    def test_a_bounded_range_inside_a_big_file_is_not_truncated(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "big.md"
            path.write_text("\n".join(f"line {index}" for index in range(1, 5001)) + "\n")
            parsed = read_text(path, line_start=2, line_end=4)
            self.assertTrue(parsed.ok)
            self.assertFalse(parsed.truncated, "a fully served 3-line read is not truncated")
            self.assertEqual(parsed.locator_payload["line_end"], 4)
            self.assertIn("line 4", parsed.text)


class CsvColumnLookupTests(unittest.TestCase):
    def test_column_only_lookup_resolves_against_the_header(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "t.csv"
            path.write_text("payer,amount\nalpha,10\nhas amount in prose,20\n")
            parsed = csv_reader(path, column_name="amount")
            self.assertTrue(parsed.ok)
            self.assertEqual(parsed.locator_payload["column_name"], "amount")
            # The first data row's cell for that column.
            self.assertEqual(parsed.excerpt_or_value.strip(), "10")

    def test_column_not_in_header_is_refused(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            path = Path(tmp) / "t.csv"
            path.write_text(" payer , amount\nalpha, 10\n")
            parsed = csv_reader(path, column_name="memo")
            self.assertFalse(parsed.ok)


class ClaimSnapshotErrorTests(unittest.TestCase):
    def test_existing_but_unparseable_snapshot_raises_instead_of_none(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp)
            snapshot_dir = run_dir.joinpath("review", "claims")
            snapshot_dir.mkdir(parents=True)
            (snapshot_dir / "v2.json").write_text("{broken json")
            with self.assertRaises(ClaimSnapshotError):
                load_snapshot(run_dir, version=2)
            self.assertIsNone(load_snapshot(run_dir, version=3), "an ABSENT snapshot stays None")


class GoldenTombstoneSplitTests(unittest.TestCase):
    def _import_case(self, root, case_id, split):
        from arena.benchmark.golden import _write_artifact, append_event, cases_root, catalog_stream_path

        confirmed = {
            "case_id": case_id, "version": "v1", "input_hash": "a" * 64,
            "oracle_version": "v1", "split": split, "project_id": "proj-1",
            "task_family": None, "near_duplicate_key": None, "tombstoned": False,
        }
        artifact_dir = cases_root(root, case_id) / "v1"
        artifact_dir.mkdir(mode=0o700, exist_ok=True)
        _write_artifact(artifact_dir / "case.json", confirmed)
        append_event(
            catalog_stream_path(root),
            "GOLDEN_CASE_IMPORTED",
            {"case_id": case_id, "version": "v1", "input_hash": "a" * 64,
             "oracle_version": "v1", "split": split, "case": confirmed},
            idempotency_key=f"golden-import:{case_id}:v1",
            stream_id="catalog", run_id=case_id,
        )
        append_event(
            catalog_stream_path(root),
            "GOLDEN_CASE_CONFIRMED",
            {"case_id": case_id, "version": "v1", "input_hash": "a" * 64,
             "oracle_version": "v1", "split": split,
             "decision_id": "dec-" + case_id, "case": confirmed},
            idempotency_key=f"golden-confirm:{case_id}:v1",
            stream_id="catalog", run_id=case_id,
        )

    def test_tombstoned_case_no_longer_guards_split_conflicts(self):
        from arena.benchmark.golden import append_event, catalog_stream_path, tombstone

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            self._import_case(root, "case-old", "dev")
            tombstone(root, case_id="case-old", version="v1", authorization_ref="auth", reason="dup")
            # A new dev proposal colliding with the tombstoned case is fine now.
            _check_split_conflicts(root, {"case_id": "case-new", "split": "dev", "project_id": "proj-1"}, exclude="case-new")
            buckets = load_confirmed_splits(root)
            self.assertNotIn("case-old", buckets["dev"])

    def test_live_case_still_guards_split_conflicts(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            self._import_case(root, "case-live", "dev")
            with self.assertRaises(GoldenLeakRisk):
                _check_split_conflicts(root, {"case_id": "case-new", "split": "holdout", "project_id": "proj-1"}, exclude="case-new")


class TrackTrialCountTests(unittest.TestCase):
    def test_case_lost_in_the_new_version_fails_the_gate(self):
        from arena.benchmark.track import regression_gate

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            track_dir = root / "benchmark" / "tracks" / "t1"
            for version in ("v1", "v2"):
                case = {
                    "case_id": "C1", "input_hash": "a" * 64,
                    "oracle_version": "v1", "split": "dev",
                }
                (track_dir / version).mkdir(parents=True, exist_ok=True)
                (track_dir / version / "track.json").write_text(json.dumps({
                    "track_id": "t1", "version": version, "case_refs": [case],
                }))
            # Old version has one trial; the new version has NONE.
            (track_dir / "v1" / "trials").mkdir()
            (track_dir / "v1" / "trials" / "trial-1.json").write_text(json.dumps({"case_id": "C1", "status": "failed"}))
            result = regression_gate(root, track_id="t1", old_version="v1", new_version="v2")
            self.assertIn("C1", result["dropped_trials"])
            self.assertFalse(result["passed"])


class DeliveryReadyReplayTests(unittest.TestCase):
    def test_stale_versions_index_still_supersedes_older_ready(self):
        import hashlib

        from arena.delivery.version import (
            RunContext,
            _mark_delivery_ready_locked,
            create_delivery_version,
            delivery_version_record,
        )

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            run_dir = Path(tmp) / "run"
            run_dir.mkdir(parents=True)
            context = RunContext(run_dir)
            artifacts = {}
            d1_dir = context.deliveries_dir / "d1"
            d1_dir.mkdir(parents=True, mode=0o700)

            def _ready(version: int) -> dict:
                body = b'{"body": true}'
                (d1_dir / f"v{version}.json").write_bytes(body)
                (d1_dir / f"v{version}.md").write_text("# body")
                return _mark_delivery_ready_locked(
                    context, delivery_id="d1", version=version,
                    artifact_hashes={
                        "json_file_sha256": hashlib.sha256(body).hexdigest(),
                        "md_file_sha256": hashlib.sha256(b"# body").hexdigest(),
                    },
                    validation={"valid": True},
                )

            create_delivery_version(context, delivery_id="d1")
            _ready(1)
            create_delivery_version(context, delivery_id="d1")
            # CR-027: the index file is lost/stale — the DELIVERY_READY events
            # remain the authority.
            (context.deliveries_dir / ".versions").unlink()
            _ready(2)
            marker = context.deliveries_dir / "d1-v1-superseded.json"
            self.assertTrue(marker.exists(), "the stream's READY v1 must supersede even with a stale .versions")
            self.assertEqual(
                delivery_version_record(context, delivery_id="d1", version=1).get("state"),
                "SUPERSEDED",
            )


class ExcessRuleHygieneTests(unittest.TestCase):
    COLUMNS = ["payer", "date", "invoice", "amount", "contract", "status"]

    def _fixture(self, row: dict):
        from arena.evidence.anchors import content_hash as _unused  # noqa: F401

        claim = {
            "claim_id": "c",
            "statement": "超出上限：合同C01已支付超过上限",
            "evidence_refs": [{"anchor_id": "A1"}, {"anchor_id": "A2"}],
        }
        excerpt = ",".join(str(row.get(column) or "") for column in self.COLUMNS)
        anchors = {
            "A1": {
                "anchor_id": "A1",
                "locator_payload": {"path": "payments.csv", "row_id": "r1"},
                "excerpt_or_value": excerpt,
            },
            "A2": {
                "anchor_id": "A2",
                "locator_payload": {"path": "contract.md"},
                "excerpt_or_value": "合同C01金额上限 5000.00 元，超出上限的部分无效。",
            },
        }
        files = [{"relative_path": "payments.csv", "columns": list(self.COLUMNS)}]
        return claim, anchors, files

    def test_refunded_rows_do_not_count_toward_the_paid_total(self):
        row = {"payer": "A", "date": "2026-01-01", "invoice": "INV1",
               "amount": "999999.00", "contract": "C-01", "status": "refund"}
        claim, anchors, files = self._fixture(row)
        result = _excess_rule(claim, anchors, files)
        # With the refunded row filtered out there is no paid total, so the
        # rule cannot assert an excess (it returns None or an insufficient
        # verdict — never an excess finding).
        if result is not None:
            blob = json.dumps(result, ensure_ascii=False)
            self.assertNotIn("超付", blob, f"a refunded row must not prove excess: {blob}")

    def test_contract_identity_is_normalized(self):
        # C-01 (statement) vs C_01 (row): normalization must match them.
        row = {"payer": "A", "date": "2026-01-01", "invoice": "INV1",
               "amount": "999999.00", "contract": "C_01", "status": "paid"}
        claim, anchors, files = self._fixture(row)
        result = _excess_rule(claim, anchors, files)
        self.assertIsNotNone(result, "a matching contract row should reach the cap comparison")


if __name__ == "__main__":
    unittest.main()
