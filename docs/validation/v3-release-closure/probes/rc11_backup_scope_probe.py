"""RC11 probe: backup authority scope and restore over-write/additions.

Run with the PRE-RC11 tree on PYTHONPATH (e.g. 5708fa4)."""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from arena.benchmark.backup import backup_root, restore_backup
from arena.benchmark.golden import _oracle_content_hash, confirm, propose
from arena.benchmark.mappings import (
    complete_evaluation,
    confirm_mapping,
    evaluation_key,
    propose_mapping,
)


def seed(root: Path) -> str:
    record = propose(
        root, case_id="case-a", version="1.0", input_hash="a" * 64,
        oracle_version="v1", split="dev", claim="ledger total",
    )
    confirm(
        root, case_id="case-a", version="1.0", redaction_confirmed=True,
        authorization_ref="a", reason="r", oracle_reviewed_hash=_oracle_content_hash(record),
        channel="cli_tty", actor="human", human_reviewer="op",
    )
    point = "case-a@1.0"
    mapping = propose_mapping(
        root, track_ref="", trial="", run_id="run-a", candidate="claude",
        point_id=point, oracle_version="v1",
    )
    confirm_mapping(
        root, mapping_id=mapping["mapping_id"], reviewer="human", channel="cli",
        reviewed_hash="h" * 16, reason="checked",
    )
    complete_evaluation(
        root,
        key=evaluation_key(
            cohort="production", run_id="run-a", candidate_id="claude",
            oracle_version="v1",
        ),
        oracle_points=[point], reviewed_point_ids=[point],
        confirmed_point_ids=[point], confirmed_false_claim_ids=[],
        actor="human", channel="cli", reason="reviewed",
    )
    return point


def run(root: Path) -> dict:
    point = seed(root)
    backup_dir = root / "backups" / "b1"
    manifest = backup_root(root, backup_dir=backup_dir)
    has_mappings = any("mappings" in str(name) for name in manifest.get("files", {}))
    has_evaluations = any("evaluations" in str(name) for name in manifest.get("files", {}))
    has_sizes = any(
        isinstance(value, dict) and "size" in value
        for value in (manifest.get("file_entries") or {}).values()
    )

    # Restore must not copy an unlisted file; baseline accepts and installs it.
    extra = backup_dir / "extra.txt"
    extra.write_text("not in the manifest", encoding="utf-8")
    fresh = root / "fresh"
    try:
        restored = restore_backup(fresh, backup_dir=backup_dir)
        restore_ok = True
        extra_restored = (fresh / "extra.txt").is_file()
    except Exception as exc:
        restored = {"error": f"{type(exc).__name__}: {exc}"}
        restore_ok = False
        extra_restored = None

    extra.unlink()
    clean_fresh = root / "fresh-clean"
    try:
        clean_restore = restore_backup(clean_fresh, backup_dir=backup_dir)
        clean_mapping = (clean_fresh / "mappings" / "events.jsonl").is_file()
        clean_evaluations = (clean_fresh / "evaluations" / "events.jsonl").is_file()
    except Exception as exc:
        clean_restore = {"error": f"{type(exc).__name__}: {exc}"}
        clean_mapping = False
        clean_evaluations = False

    return {
        "manifest_has_mappings_stream": has_mappings,
        "manifest_has_evaluations_stream": has_evaluations,
        "manifest_has_target_size_type_entries": has_sizes,
        "restore_succeeded_with_unlisted_file_in_backup": restore_ok,
        "unlisted_file_was_installed": extra_restored,
        "restore_result": restored,
        "fresh_root_has_mapping_stream_after_clean_restore": clean_mapping,
        "fresh_root_has_evaluation_stream_after_clean_restore": clean_evaluations,
        "clean_restore_result": clean_restore,
        "oracle_point": point,
    }


with tempfile.TemporaryDirectory() as tmp:
    print(json.dumps(run(Path(tmp)), ensure_ascii=False, indent=2))
