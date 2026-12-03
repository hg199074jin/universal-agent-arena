"""Evidence placement: copy frozen evidence artifacts into worker workspaces.

Copy-only placement (never symlinks): Document gets ``<workspace>/evidence/``
and ``EVIDENCE.md``; Build gets worktree-root ``evidence/`` and ``EVIDENCE.md``.
Placement refreshes ``PreparedWorkspace.prepared_hashes`` so Document freeze
verification passes; Burn-style zero git metadata writes; evidence and
EVIDENCE.md are excluded from candidate snapshots at freeze time.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import stat
from pathlib import Path
from typing import Any

from ..workspaces import RUNNER_OWNED_FILES, _hash_prepared, _sha256, _write_readonly
from .ingest import EvidenceSnapshot

EVIDENCE_GUIDE = """# Evidence guide

This run imported a frozen evidence snapshot (ingest) before inputs were frozen.

- `evidence/manifest-summary.json`: per-file hashes, types, parse status, coverage limits.
- `evidence/anchors.json`: stable anchor ids bound to a file + locator + excerpt hash.
- `evidence/view/`: readable rendering of each anchored file (convenience only).

## How to cite evidence

Reference exactly one anchor per claim: `anchor_id` (e.g. `A1b2c3...`) plus the
excerpt or value you rely on. Do not paraphrase positions; use the anchor id so
judges can re-resolve it against the frozen snapshot. Anchors are stable within
this run's snapshot; anchors you cannot resolve must be reported as unverified,
never guessed.
"""


def _copy_evidence_tree(snapshot: EvidenceSnapshot, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name in ("manifest-summary.json", "anchors.json"):
        shutil.copyfile(snapshot.summary_path.parent / name, destination / name)
        os.chmod(destination / name, 0o444)
    view_source = snapshot.view_dir
    view_target = destination / "view"
    if view_target.exists():
        shutil.rmtree(view_target)
    view_target.mkdir(mode=0o700)
    for path in sorted(view_source.rglob("*")):
        if path.is_file():
            target = view_target / path.relative_to(view_source)
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copyfile(path, target)
            os.chmod(target, 0o444)


def _write_evidence_guide(workspace: Path) -> Path:
    guide = workspace / "EVIDENCE.md"
    _write_readonly(guide, EVIDENCE_GUIDE)
    return guide


def place_evidence(workspace, snapshot: EvidenceSnapshot) -> dict[str, Any]:
    """Copy evidence artifacts into one prepared workspace (copy-only)."""
    cwd = Path(workspace.cwd)
    is_build = getattr(workspace, "workspace_type", None) == "Build"
    _copy_evidence_tree(snapshot, cwd / "evidence")
    guide = _write_evidence_guide(cwd)
    if is_build:
        # Build freeze does not verify prepared hashes; evidence still lands
        # untracked and is excluded from the candidate snapshot + diff.
        return {"evidence_dir": str(cwd / "evidence"), "guide": str(guide)}
    # Document: refresh prepared hashes so _verify_prepared accepts the added
    # evidence/ tree and EVIDENCE.md at freeze time.
    workspace.prepared_hashes = _hash_prepared(cwd)
    return {"evidence_dir": str(cwd / "evidence"), "guide": str(guide)}
