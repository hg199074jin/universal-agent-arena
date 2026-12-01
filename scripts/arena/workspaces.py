from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ArenaConfig


class IntegrityError(RuntimeError):
    pass


class SetupError(RuntimeError):
    pass


EXCLUDED_INPUT_NAMES = {
    ".git",
    ".env",
    ".DS_Store",
    "node_modules",
    "__pycache__",
    "credentials.json",
    "logins.json",
    "auth.json",
}
SENSITIVE_SUFFIXES = {".key", ".pem"}
OPENCODE_PERMISSIONS = """{
  "$schema": "https://opencode.ai/config.json",
  "permissions": [
    { "action": "read", "resource": "*", "effect": "allow" },
    { "action": "edit", "resource": "*", "effect": "allow" },
    { "action": "shell", "resource": "*", "effect": "deny" },
    { "action": "shell", "resource": "printf *", "effect": "allow" },
    { "action": "shell", "resource": "cat *", "effect": "allow" },
    { "action": "shell", "resource": "rg *", "effect": "allow" },
    { "action": "shell", "resource": "ls *", "effect": "allow" },
    { "action": "shell", "resource": "find *", "effect": "allow" },
    { "action": "shell", "resource": "mkdir *", "effect": "allow" },
    { "action": "shell", "resource": "python3 *", "effect": "allow" },
    { "action": "shell", "resource": "git *", "effect": "allow" },
    { "action": "shell", "resource": "node *", "effect": "allow" },
    { "action": "shell", "resource": "npm *", "effect": "allow" },
    { "action": "shell", "resource": "pytest *", "effect": "allow" },
    { "action": "shell", "resource": "unittest *", "effect": "allow" },
    { "action": "shell", "resource": "sed *", "effect": "allow" },
    { "action": "shell", "resource": "awk *", "effect": "allow" },
    { "action": "shell", "resource": "head *", "effect": "allow" },
    { "action": "shell", "resource": "tail *", "effect": "allow" },
    { "action": "shell", "resource": "wc *", "effect": "allow" },
    { "action": "shell", "resource": "sort *", "effect": "allow" },
    { "action": "shell", "resource": "uniq *", "effect": "allow" },
    { "action": "shell", "resource": "diff *", "effect": "allow" }
  ]
}
"""


@dataclass
class PreparedWorkspace:
    worker_id: str
    cwd: Path
    archive_dir: Path
    workspace_type: str
    task_sha256: str
    source_root: Path
    source_snapshot: dict[str, Any]
    source_head: str | None = None
    setup_status: str = "READY"
    snapshot_dir: Path | None = None
    frozen_hashes: dict[str, str] = field(default_factory=dict)
    untracked_files: list[str] = field(default_factory=list)
    diff_path: Path | None = None
    test_diff_path: Path | None = None

    @property
    def head(self) -> str | None:
        return self.source_head


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_excluded_input(path: Path) -> bool:
    name = path.name
    return (
        name in EXCLUDED_INPUT_NAMES
        or name.startswith(".env.")
        or path.suffix.lower() in SENSITIVE_SUFFIXES
    )


def document_manifest(source: Path) -> dict[str, Any]:
    if not source.is_dir():
        raise IntegrityError(f"input source is not a directory: {source}")
    files: dict[str, Any] = {}
    total_bytes = 0
    max_path_length = 0
    for root, dirs, names in os.walk(source, followlinks=False):
        root_path = Path(root)
        for dirname in list(dirs):
            path = root_path / dirname
            if path.is_symlink():
                raise IntegrityError(f"symlink directory is not allowed: {path}")
            if _is_excluded_input(path):
                dirs.remove(dirname)
        for filename in names:
            path = root_path / filename
            if path.is_symlink():
                raise IntegrityError(f"symlink file is not allowed: {path}")
            if _is_excluded_input(path):
                continue
            mode = path.stat().st_mode
            if not stat.S_ISREG(mode):
                raise IntegrityError(f"special file is not allowed: {path}")
            relative = path.relative_to(source).as_posix()
            size = path.stat().st_size
            files[relative] = {"sha256": _sha256(path), "bytes": size}
            total_bytes += size
            max_path_length = max(max_path_length, len(relative))
    return {"files": files, "total_bytes": total_bytes, "file_count": len(files), "max_path_length": max_path_length}


def _copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(["cp", "-c", str(source), str(destination)], check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError):
        shutil.copy2(source, destination)
    if destination.stat().st_ino == source.stat().st_ino:
        raise IntegrityError(f"copy did not create an independent inode: {destination}")


def _copy_tree(source: Path, destination: Path, exclude: set[str] | None = None) -> dict[str, str]:
    exclude = exclude or set()
    hashes: dict[str, str] = {}
    for root, dirs, files in os.walk(source, followlinks=False):
        root_path = Path(root)
        for dirname in list(dirs):
            path = root_path / dirname
            if path.is_symlink():
                raise IntegrityError(f"symlink in candidate snapshot: {path}")
            if dirname in exclude:
                dirs.remove(dirname)
        for filename in files:
            path = root_path / filename
            if path.is_symlink():
                raise IntegrityError(f"symlink in candidate snapshot: {path}")
            if filename in exclude:
                continue
            relative = path.relative_to(source)
            target = destination / relative
            _copy_file(path, target)
            hashes[relative.as_posix()] = _sha256(target)
    return hashes


def _write_readonly(path: Path, text: str) -> None:
    path.write_text(text)
    path.chmod(0o444)


def _write_opencode_config(workspace: Path) -> None:
    _write_readonly(workspace / "opencode.jsonc", OPENCODE_PERMISSIONS)


def _write_worker_schema(workspace: Path) -> None:
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "worker-result.schema.json"
    if not schema_path.exists():
        raise SetupError("worker-result.schema.json is missing from ARENA_ROOT")
    _write_readonly(workspace / "worker-result.schema.json", schema_path.read_text())


def _new_workspace_root(config: ArenaConfig) -> Path:
    configured = getattr(config, "workspace_root", None)
    if configured:
        base = Path(configured).expanduser()
        if not base.is_absolute():
            raise IntegrityError("configured workspace_root must be absolute")
        base.mkdir(parents=True, exist_ok=True, mode=0o700)
        root = base / f"arena-{secrets.token_hex(8)}"
        root.mkdir(mode=0o700)
        return root
    root = Path(tempfile.mkdtemp(prefix="arena-"))
    root.chmod(0o700)
    return root


def _archive_worker_dir(run_dir: Path, worker_id: str) -> Path:
    path = run_dir / "workers" / worker_id
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def prepare_document_workspaces(
    run_dir: str | Path,
    source: str | Path,
    config: ArenaConfig,
    task_text: str,
) -> dict[str, PreparedWorkspace]:
    source = Path(source).resolve()
    run_dir = Path(run_dir)
    manifest = document_manifest(source)
    if manifest["file_count"] > config.input_max_files:
        raise IntegrityError(f"input file count exceeds limit: {manifest['file_count']}")
    if manifest["total_bytes"] > config.input_max_bytes:
        raise IntegrityError(f"input byte size exceeds limit: {manifest['total_bytes']}")
    if manifest["max_path_length"] > 240:
        raise IntegrityError("input path length exceeds safe limit")
    workspace_root = _new_workspace_root(config)
    free = shutil.disk_usage(workspace_root).free
    if free < manifest["total_bytes"] * 2 + 16 * 1024 * 1024:
        raise IntegrityError("insufficient disk space for input copies and output")
    task_hash = hashlib.sha256(task_text.encode()).hexdigest()
    workspaces: dict[str, PreparedWorkspace] = {}
    try:
        for worker_id, agent in config.agents.items():
            if not agent.enabled:
                continue
            workspace = workspace_root / secrets.token_hex(6)
            workspace.mkdir(mode=0o700)
            input_dir = workspace / "input"
            input_dir.mkdir()
            for relative in manifest["files"]:
                _copy_file(source / relative, input_dir / relative)
            for root, dirs, files in os.walk(input_dir):
                Path(root).chmod(0o555)
                for filename in files:
                    (Path(root) / filename).chmod(0o444)
            _write_readonly(workspace / "TASK.md", task_text)
            _write_opencode_config(workspace)
            _write_worker_schema(workspace)
            (workspace / "output").mkdir(mode=0o700)
            archive_dir = _archive_worker_dir(run_dir, worker_id)
            workspaces[worker_id] = PreparedWorkspace(
                worker_id=worker_id,
                cwd=workspace,
                archive_dir=archive_dir,
                workspace_type="Document",
                task_sha256=task_hash,
                source_root=source,
                source_snapshot=manifest,
            )
        return workspaces
    except Exception:
        shutil.rmtree(workspace_root, ignore_errors=True)
        raise


def _git(repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True, env=env)


def _repo_status(repo: Path) -> str:
    return _git(repo, "status", "--porcelain").stdout.strip()


def prepare_build_workspaces(
    run_dir: str | Path,
    repo: str | Path,
    config: ArenaConfig,
    task_text: str,
    allow_dirty: bool = False,
) -> dict[str, PreparedWorkspace]:
    repo = Path(repo).resolve()
    run_dir = Path(run_dir)
    if _repo_status(repo) and not allow_dirty:
        raise IntegrityError("Build source repository is dirty")
    head = _git(repo, "rev-parse", "HEAD").stdout.strip()
    workspace_root = _new_workspace_root(config)
    task_hash = hashlib.sha256(task_text.encode()).hexdigest()
    workspaces: dict[str, PreparedWorkspace] = {}
    try:
        for worker_id, agent in config.agents.items():
            if not agent.enabled:
                continue
            workspace = workspace_root / secrets.token_hex(6)
            _git(repo, "worktree", "add", "--detach", str(workspace), head)
            try:
                _write_readonly(workspace / "TASK.md", task_text)
                _write_opencode_config(workspace)
                _write_worker_schema(workspace)
                (workspace / "output").mkdir(mode=0o700)
                if config.bootstrap_argv:
                    env = os.environ.copy()
                    for name in config.environment_denylist:
                        env.pop(name, None)
                    env["PWD"] = str(workspace)
                    proc = subprocess.run(
                        config.bootstrap_argv,
                        cwd=workspace,
                        env=env,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=config.timeouts.setup,
                    )
                    if proc.returncode != 0:
                        raise SetupError(f"bootstrap failed for {worker_id}: {proc.stderr[-1000:]}")
                archive_dir = _archive_worker_dir(run_dir, worker_id)
                workspaces[worker_id] = PreparedWorkspace(
                    worker_id=worker_id,
                    cwd=workspace,
                    archive_dir=archive_dir,
                    workspace_type="Build",
                    task_sha256=task_hash,
                    source_root=repo,
                    source_snapshot={"head": head, "clean": not bool(_repo_status(repo))},
                    source_head=head,
                )
            except Exception:
                _git(repo, "worktree", "remove", "--force", str(workspace), check=False)
                raise
        return workspaces
    except Exception:
        shutil.rmtree(workspace_root, ignore_errors=True)
        raise


def _verify_frozen_hashes(snapshot_dir: Path, expected: dict[str, str]) -> None:
    actual = {}
    for root, dirs, files in os.walk(snapshot_dir, followlinks=False):
        for filename in files:
            path = Path(root) / filename
            if path.is_symlink():
                raise IntegrityError(f"symlink appeared in frozen snapshot: {path}")
            actual[path.relative_to(snapshot_dir).as_posix()] = _sha256(path)
    if actual != expected:
        raise IntegrityError("frozen snapshot hash mismatch")


def _diff_with_untracked(repo: Path, head: str, untracked: list[str], index_path: Path, paths: list[str] | None = None) -> str:
    env = os.environ.copy()
    env["GIT_INDEX_FILE"] = str(index_path)
    try:
        _git(repo, "read-tree", head, env=env)
        if untracked:
            _git(repo, "add", "-N", "--", *untracked, env=env)
        argv = ["diff", "--binary", head]
        if paths:
            argv.extend(["--", *paths])
        return _git(repo, *argv, env=env).stdout
    finally:
        try:
            index_path.unlink()
        except FileNotFoundError:
            pass


def freeze_workspace(workspace: PreparedWorkspace) -> PreparedWorkspace:
    if workspace.snapshot_dir is not None:
        _verify_frozen_hashes(workspace.snapshot_dir, workspace.frozen_hashes)
        return workspace
    if workspace.workspace_type == "Document":
        current = document_manifest(workspace.source_root)
        if current != workspace.source_snapshot:
            raise IntegrityError("Document source changed during run")
        source = workspace.cwd / "output"
        if not source.exists():
            source.mkdir()
        snapshot_dir = workspace.archive_dir / "snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        snapshot_dir.mkdir(parents=True, mode=0o700)
        hashes = _copy_tree(source, snapshot_dir)
    else:
        current_head = _git(workspace.source_root, "rev-parse", "HEAD").stdout.strip()
        if current_head != workspace.source_head or _repo_status(workspace.source_root):
            raise IntegrityError("Build source repository changed during run")
        workspace.untracked_files = _git(workspace.cwd, "ls-files", "--others", "--exclude-standard").stdout.splitlines()
        for relative in workspace.untracked_files:
            if Path(relative).name in EXCLUDED_INPUT_NAMES or Path(relative).suffix.lower() in SENSITIVE_SUFFIXES:
                raise IntegrityError(f"sensitive untracked file in candidate: {relative}")
        diff = _diff_with_untracked(
            workspace.cwd,
            workspace.source_head,
            workspace.untracked_files,
            workspace.archive_dir / ".diff-index",
        )
        workspace.diff_path = workspace.archive_dir / "diff.patch"
        workspace.diff_path.write_text(diff)
        test_diff = _diff_with_untracked(
            workspace.cwd,
            workspace.source_head,
            workspace.untracked_files,
            workspace.archive_dir / ".test-diff-index",
            [
                "tests",
                "test",
                "pyproject.toml",
                "setup.cfg",
                "tox.ini",
                "pytest.ini",
                "package.json",
                ".github",
            ],
        )
        workspace.test_diff_path = workspace.archive_dir / "test-changes.patch"
        workspace.test_diff_path.write_text(test_diff)
        snapshot_dir = workspace.archive_dir / "snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        snapshot_dir.mkdir(parents=True, mode=0o700)
        hashes = _copy_tree(workspace.cwd, snapshot_dir, exclude={".git", "opencode.jsonc"})
    workspace.snapshot_dir = snapshot_dir
    workspace.frozen_hashes = hashes
    _verify_frozen_hashes(snapshot_dir, hashes)
    return workspace


def verify_candidate(workspace: PreparedWorkspace, config: ArenaConfig) -> dict[str, Any]:
    if workspace.snapshot_dir is None:
        freeze_workspace(workspace)
    if not config.acceptance_argv:
        return {"status": "NOT_VERIFIED", "passed": False, "reason": "acceptance_argv_not_configured"}
    verification_root = Path(tempfile.mkdtemp(prefix="arena-verify-"))
    try:
        repo = verification_root / "repo"
        shutil.copytree(workspace.snapshot_dir, repo)
        _git(repo, "init")
        _git(repo, "add", ".")
        _git(repo, "-c", "user.name=Arena", "-c", "user.email=arena@localhost", "commit", "-m", "frozen candidate")
        env = os.environ.copy()
        for name in config.environment_denylist:
            env.pop(name, None)
        env["PWD"] = str(repo)
        proc = subprocess.run(
            config.acceptance_argv,
            cwd=repo,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=config.timeouts.verification,
        )
        return {
            "status": "PASSED" if proc.returncode == 0 else "FAILED",
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout_tail": proc.stdout[-16_000:],
            "stderr_tail": proc.stderr[-16_000:],
            "acceptance_argv": config.acceptance_argv,
        }
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT", "passed": False, "reason": "verification_timeout"}
    except Exception as exc:
        return {"status": "ERROR", "passed": False, "reason": str(exc)}
    finally:
        shutil.rmtree(verification_root, ignore_errors=True)
