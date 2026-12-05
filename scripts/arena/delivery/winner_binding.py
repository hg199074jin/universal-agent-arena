"""S14 / F-R16: produce the real apply binding for a frozen Build winner.

Before this module the Web plan endpoint read ``run/apply/winner-binding.json``
and nothing in the repository wrote it (``grep -rn "winner-binding" scripts/``
matched only the reader). A Build run could freeze a winner and still have no
way to produce a plan, so the only route to a Web plan was hand-writing the
binding — the fake fixture S14 explicitly forbids.

The binding is DERIVED from artifacts the run already froze, never invented:

  ``judge/scorecard.json``  -> which slot won
  ``blind-map.json``        -> slot -> worker id (the run's own mapping)
  ``workers/<worker>/diff.patch`` -> that worker's real diff
  ``workers/<worker>/source-head.txt`` -> the base commit the candidate was cut from

Only the winner's diff is used. A losing candidate's work must never appear in
the patches, because apply writes files: including a loser would apply work the
operator did not choose.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

BINDING_VERSION = 1


class WinnerBindingError(RuntimeError):
    """No honest binding can be produced for this run."""


def _read_json(path: Path, *, what: str) -> dict:
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise WinnerBindingError(f"{what} is unreadable ({exc})")
    if not isinstance(payload, dict):
        raise WinnerBindingError(f"{what} is not a JSON object")
    return payload


# A unified diff header pair: "--- a/<path>" then "+++ b/<path>". New files use
# /dev/null on the left. Quoted paths (spaces/unicode) are handled by taking the
# header text verbatim up to the tab that git appends for timestamps.
_DIFF_HEADER = re.compile(r"^diff --git a/(?P<a>.+?) b/(?P<b>.+)$", re.MULTILINE)


def _changed_paths(diff_text: str) -> list[str]:
    """The target paths a unified diff touches, in diff order.

    The diff is used to identify WHICH files changed. It is deliberately not
    used as the patch payload: ``apply_plan`` writes each ``patches[path]``
    entry wholesale as the file's new content, so a unified diff written there
    would corrupt the file (it would contain the diff text, not the file).
    """
    if not diff_text.strip():
        return []
    paths: list[str] = []
    boundaries = [match.start() for match in _DIFF_HEADER.finditer(diff_text)]
    if not boundaries:
        raise WinnerBindingError("the winner diff has no recognizable file header")
    if boundaries[0] != 0:
        raise WinnerBindingError("the winner diff has content before its first file header")
    boundaries.append(len(diff_text))
    for start, end in zip(boundaries, boundaries[1:]):
        header = _DIFF_HEADER.match(diff_text[start:end])
        if header is None:
            continue
        target = header.group("b").strip()
        if target == "/dev/null":
            # A pure deletion: the file to rewrite is the left-hand side.
            target = header.group("a").strip()
        if target.startswith('"') and target.endswith('"'):
            target = target[1:-1]
        if not target or target == "/dev/null":
            raise WinnerBindingError("a diff hunk does not name a target file")
        if target in paths:
            raise WinnerBindingError(f"the winner diff names {target!r} twice")
        paths.append(target)
    return paths


def _frozen_contents(worker_dir: Path, paths: list[str]) -> tuple[dict[str, str], list[str]]:
    """Read each changed file's POST-CHANGE content from the frozen snapshot.

    ``workers/<worker>/snapshot/`` is the frozen candidate tree the review and
    verification actually scored, so it is the authoritative new content.
    Returns (contents, deletions). A path absent from the snapshot is a
    deletion — the file must not exist after apply.
    """
    snapshot_dir = worker_dir / "snapshot"
    contents: dict[str, str] = {}
    deletions: list[str] = []
    for relative in paths:
        candidate = snapshot_dir / relative
        if candidate.is_file():
            contents[relative] = candidate.read_text(errors="replace")
        elif candidate.exists():
            raise WinnerBindingError(f"the frozen snapshot path {relative!r} is not a regular file")
        else:
            deletions.append(relative)
    return contents, deletions


def _winner_worker(run_dir: Path) -> tuple[str, str]:
    scorecard_path = run_dir / "judge" / "scorecard.json"
    if not scorecard_path.exists():
        raise WinnerBindingError("no frozen winner exists (judge/scorecard.json is absent)")
    scorecard = _read_json(scorecard_path, what="the frozen scorecard")
    slot = scorecard.get("winner_slot") or scorecard.get("winner")
    if not isinstance(slot, str) or not slot:
        raise WinnerBindingError("the frozen scorecard names no winner slot")
    blind_map = _read_json(run_dir / "blind-map.json", what="the blind map")
    worker = blind_map.get(slot)
    if not isinstance(worker, str) or not worker:
        raise WinnerBindingError(
            f"the frozen winner slot {slot!r} does not map to a worker in the blind map"
        )
    return slot, worker


def _source_head_from_runtime(run_dir: Path, worker: str, manifest: dict) -> str:
    """The base commit the winning candidate was cut from.

    ``worker-runtime.json`` is the authoritative record the runner writes before
    launching the candidates (it carries ``source_head`` per worker). The
    manifest's ``workers`` map is the second source. Never invent a commit: an
    empty base head would let ``plan_apply`` bind "whatever HEAD is now", which
    is exactly the stale-base risk apply exists to refuse.
    """
    runtime_path = run_dir / "worker-runtime.json"
    if runtime_path.exists():
        runtime = _read_json(runtime_path, what="the worker runtime record")
        for entry in runtime.get("workers") or []:
            if isinstance(entry, dict) and entry.get("worker_id") == worker:
                head = str(entry.get("source_head") or "").strip()
                if head:
                    return head
    workers = manifest.get("workers") or {}
    record = workers.get(worker) if isinstance(workers, dict) else None
    if isinstance(record, dict):
        return str(record.get("source_head") or "").strip()
    return ""


def produce_winner_binding(run_dir: Path) -> dict:
    """Write ``run/apply/winner-binding.json`` for a frozen Build winner.

    Returns the binding. Raises ``WinnerBindingError`` when no honest binding
    exists — an absent diff is never silently reported as "no changes", because
    that would tell the operator the winner changed nothing when in fact the
    evidence is missing.
    """
    run_dir = Path(run_dir)
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.exists():
        raise WinnerBindingError("no run manifest exists")
    manifest = _read_json(manifest_path, what="the run manifest")
    workspace_type = manifest.get("workspace_type")
    if workspace_type != "Build":
        raise WinnerBindingError(
            f"only a Build run has an applicable diff (this run is {workspace_type or 'unknown'})"
        )

    slot, worker = _winner_worker(run_dir)

    worker_dir = run_dir / "workers" / worker
    diff_path = worker_dir / "diff.patch"
    if not diff_path.exists():
        raise WinnerBindingError(
            f"the winning worker {worker!r} recorded no diff; there is nothing to bind"
        )
    diff_text = diff_path.read_text(errors="replace")

    head_path = worker_dir / "source-head.txt"
    if head_path.exists():
        base_head = head_path.read_text().strip()
    else:
        base_head = _source_head_from_runtime(run_dir, worker, manifest)
    if not base_head:
        raise WinnerBindingError(
            f"the winning worker {worker!r} recorded no source head; the plan cannot bind a base commit"
        )

    changed = _changed_paths(diff_text)
    contents, deletions = _frozen_contents(worker_dir, changed)
    if deletions:
        # apply_plan can only WRITE content; it cannot delete a file. Recording
        # a deletion as an empty patch would leave an empty file behind and
        # silently report success, so a winner that deletes files cannot be
        # applied through this path and must say so.
        raise WinnerBindingError(
            "the winning candidate deletes files, which this apply path cannot express: "
            + ", ".join(sorted(deletions))
        )
    binding = {
        "binding_version": BINDING_VERSION,
        "winning_slot": slot,
        "winning_worker": worker,
        "workspace_type": workspace_type,
        "base_head": base_head,
        "files": sorted(contents),
        "patches": {path: contents[path] for path in sorted(contents)},
        "no_changes": not contents,
        "diff_sha256": _sha256(diff_text),
    }
    target = run_dir / "apply" / "winner-binding.json"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(binding, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    tmp.chmod(0o600)
    tmp.replace(target)
    return binding


def _sha256(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode()).hexdigest()
