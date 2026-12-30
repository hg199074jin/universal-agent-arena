"""S14 / F-R16 / RC04: produce the real apply binding for a frozen Build winner.

The binding is DERIVED from artifacts the run already froze, never invented:

  ``judge/scorecard.json``            -> which slot won
  ``blind-map.json``                  -> slot -> worker id
  ``workers/<worker>/diff.patch``     -> proof the winner changed something
  ``workers/<worker>/snapshot/``      -> the exact frozen candidate tree
  ``workers/<worker>/source-head.txt``-> the base commit

RC04: changed paths and modes are computed by comparing the frozen snapshot
with the real git tree at ``base_head`` (git blob hashes), not by parsing a
unified diff with a regular expression. Text add/modify/delete are supported;
binary/symlink/submodule/special files BLOCK the binding with the observed
old/new state so an operator can handle them explicitly.
"""
from __future__ import annotations

import hashlib
import json
import stat
import subprocess
from pathlib import Path

BINDING_VERSION = 1
_RUNNER_ROOT = {"TASK.md", "opencode.jsonc", "worker-result.schema.json", "EVIDENCE.md"}
_EXCLUDED_DIRS = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", "evidence",
    "node_modules", ".venv", ".tox",
}


class WinnerBindingError(RuntimeError):
    """No honest binding can be produced for this run."""


def _read_json(path: Path, *, what: str) -> dict:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WinnerBindingError(f"{what} is unreadable ({exc})")
    if not isinstance(payload, dict):
        raise WinnerBindingError(f"{what} is not a JSON object")
    return payload


def _excluded(relative: str) -> bool:
    parts = relative.split("/")
    if parts[0] == "output":
        return True
    if len(parts) == 1 and parts[0] in _RUNNER_ROOT:
        return True
    if any(part in _EXCLUDED_DIRS for part in parts[:-1]):
        return True
    return parts[-1].endswith(".pyc")


def _git_blob_sha(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode("ascii")
    return hashlib.sha1(header + data).hexdigest()


def _base_tree(repo: Path, base_head: str) -> dict[str, dict]:
    proc = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", base_head],
        capture_output=True,
        text=False,
        check=False,
    )
    if proc.returncode != 0:
        raise WinnerBindingError(
            "cannot read the base git tree: "
            + proc.stderr.decode("utf-8", "replace")[-300:]
        )
    entries: dict[str, dict] = {}
    for raw in proc.stdout.split(b"\0"):
        if not raw:
            continue
        try:
            meta, raw_path = raw.split(b"\t", 1)
            mode, kind, sha = meta.split(b" ", 2)
            path = raw_path.decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise WinnerBindingError(f"unreadable git tree entry: {exc}")
        entries[path] = {
            "mode": mode.decode("ascii"),
            "kind": kind.decode("ascii"),
            "sha": sha.decode("ascii"),
        }
    return entries


def _snapshot_files(snapshot_dir: Path) -> tuple[dict[str, tuple[int, bytes]], list[str]]:
    """Read every applicable regular file; return (path -> (mode, bytes), bad)."""
    files: dict[str, tuple[int, bytes]] = {}
    bad: list[str] = []
    for root, dirs, names in os_walk(snapshot_dir):
        root_path = Path(root)
        for dirname in list(dirs):
            if dirname in _EXCLUDED_DIRS or (root_path == snapshot_dir and dirname == "output"):
                dirs.remove(dirname)
        for name in names:
            path = root_path / name
            relative = path.relative_to(snapshot_dir).as_posix()
            if _excluded(relative):
                continue
            if path.is_symlink():
                bad.append(f"symlink:{relative}")
                continue
            if not stat.S_ISREG(path.lstat().st_mode):
                bad.append(f"special:{relative}")
                continue
            data = path.read_bytes()
            if b"\x00" in data:
                bad.append(f"binary:{relative}")
                continue
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                bad.append(f"non-utf8:{relative}")
                continue
            mode = stat.S_IMODE(path.lstat().st_mode) & 0o777
            files[relative] = (0o755 if mode & 0o111 else 0o644, data)
    return files, bad


def os_walk(root: Path):
    import os

    return os.walk(root, followlinks=False)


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
    """Write ``run/apply/winner-binding.json`` for a frozen Build winner."""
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
    diff_text = diff_path.read_text(errors="replace", encoding="utf-8")

    head_path = worker_dir / "source-head.txt"
    if head_path.exists():
        base_head = head_path.read_text(encoding="utf-8").strip()
    else:
        base_head = _source_head_from_runtime(run_dir, worker, manifest)
    if not base_head:
        raise WinnerBindingError(
            f"the winning worker {worker!r} recorded no source head; the plan cannot bind a base commit"
        )

    repo = Path(str(manifest.get("source_root") or manifest.get("input_path") or "")).resolve()
    if not (repo / ".git").exists():
        raise WinnerBindingError("the run's source repository is no longer available")
    base_tree = _base_tree(repo, base_head)
    snapshot_dir = worker_dir / "snapshot"
    if not snapshot_dir.is_dir():
        raise WinnerBindingError("the winning worker has no frozen snapshot")
    snapshot, bad = _snapshot_files(snapshot_dir)

    patches: dict[str, str] = {}
    files: list[str] = []
    deletions: list[str] = []
    modes: dict[str, int] = {}
    unsupported: list[dict] = []

    for relative, (mode, data) in sorted(snapshot.items()):
        base = base_tree.get(relative)
        # CR-019: the special base modes are checked BEFORE the blob-kind skip,
        # so a submodule (kind=commit, mode=160000) or symlink (120000) that the
        # candidate modified or replaced BLOCKS the binding instead of silently
        # vanishing from it.
        if base is not None and base["mode"] in {"120000", "160000"}:
            if base["sha"] != _git_blob_sha(data):
                unsupported.append({
                    "path": relative,
                    "reason": "symlink/submodule base mode is not supported",
                    "base_mode": base["mode"],
                })
            continue
        if base is not None and base["kind"] != "blob":
            unsupported.append({
                "path": relative,
                "reason": "non-blob base entry is not supported",
                "base_kind": base["kind"],
            })
            continue
        if base is not None and base["sha"] == _git_blob_sha(data):
            base_mode = 0o755 if base["mode"] == "100755" else 0o644
            if base_mode == mode:
                continue
            # CR-019: content is unchanged but the executable bit moved
            # (chmod +x / chmod -x). Skipping here would silently drop the
            # mode change, so the path still becomes a binding operation.
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            unsupported.append({"path": relative, "reason": "non-utf-8 content"})
            continue
        patches[relative] = text
        files.append(relative)
        modes[relative] = mode

    excluded_deletions: list[str] = []
    for relative, base in sorted(base_tree.items()):
        if _excluded(relative) or relative in snapshot:
            continue
        # CR-019: a deleted symlink/submodule must be recorded (and blocked)
        # like any other special-mode deletion — checked BEFORE the blob skip.
        if base["mode"] in {"120000", "160000"}:
            excluded_deletions.append(relative)
            continue
        if base["kind"] != "blob":
            continue
        deletions.append(relative)

    for entry in bad:
        kind, _, relative = entry.partition(":")
        unsupported.append({
            "path": relative,
            "reason": f"{kind} content is not supported by text apply",
            "base": base_tree.get(relative),
        })
    for relative in excluded_deletions:
        unsupported.append({
            "path": relative,
            "reason": "symlink/submodule deletion is not supported",
            "base": base_tree.get(relative),
        })

    if unsupported:
        target = run_dir / "apply" / "unsupported-winner-binding.json"
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        target.write_text(
            json.dumps({"winner": worker, "base_head": base_head, "unsupported": unsupported},
                       indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        listed = ", ".join(item["path"] for item in unsupported[:8])
        raise WinnerBindingError(
            f"BLOCKED: the winning candidate needs unsupported operations: {listed}. "
            "See apply/unsupported-winner-binding.json for the observed state."
        )

    binding = {
        "binding_version": BINDING_VERSION,
        "winning_slot": slot,
        "winning_worker": worker,
        "workspace_type": workspace_type,
        "base_head": base_head,
        "files": sorted(files),
        "deletions": sorted(deletions),
        "modes": {path: modes[path] for path in sorted(modes)},
        "patches": {path: patches[path] for path in sorted(patches)},
        "no_changes": not files and not deletions,
        "diff_sha256": hashlib.sha256(diff_text.encode()).hexdigest(),
    }
    target = run_dir / "apply" / "winner-binding.json"
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = target.with_name(target.name + f".{__import__('os').getpid()}.tmp")
    tmp.write_text(json.dumps(binding, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    tmp.chmod(0o600)
    tmp.replace(target)
    return binding
