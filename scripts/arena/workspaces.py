from __future__ import annotations

import hashlib
import json
import os
import secrets
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .adapters.base import build_workspace_env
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
RUNNER_OWNED_FILES = {"TASK.md", "opencode.jsonc", "worker-result.schema.json", "EVIDENCE.md"}
OUTPUT_ALLOWED_FILES = {"result.json", "report.md", "last-message.txt"}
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
    prepared_hashes: dict[str, str] = field(default_factory=dict)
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


def _reject_symlink_root(path: Path, *, what: str) -> None:
    """CR-001: a symlinked CONTAINER is never walked, never copied.

    ``os.walk(source, followlinks=False)`` still follows ``source`` itself when
    source is a symlink to a directory, so an untrusted sandboxed worker could
    point ``workspace/output`` at an arbitrary host directory and have the
    runner copy (exfiltrate) it into the frozen snapshot. lstat (never stat)
    the final component before any walk.
    """
    if path.is_symlink():
        raise IntegrityError(f"{what} must not be a symlink: {path}")


def _reject_special_entry(path: Path, *, context: str) -> int:
    """lstat one walk entry and refuse symlinks and non-regular/non-dir files.

    A FIFO (or socket/device) inside the tree would otherwise hang ``cp``/``open``
    forever during freeze or hashing (CR-001); a symlink swapped in after the
    walk listed it must not be dereferenced.
    """
    try:
        st = path.lstat()
    except FileNotFoundError:
        raise IntegrityError(f"{context} entry disappeared during walk: {path}") from None
    if stat.S_ISLNK(st.st_mode):
        raise IntegrityError(f"symlink in {context}: {path}")
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISDIR(st.st_mode)):
        raise IntegrityError(f"special file in {context}: {path}")
    return st.st_mode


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


def _copy_tree(
    source: Path,
    destination: Path,
    exclude: set[str] | None = None,
    exclude_root: set[str] | None = None,
    exclude_suffixes: set[str] | None = None,
    exclude_relative: set[str] | None = None,
) -> dict[str, str]:
    exclude = exclude or set()
    exclude_root = exclude_root or set()
    exclude_suffixes = exclude_suffixes or set()
    exclude_relative = exclude_relative or set()
    hashes: dict[str, str] = {}
    _reject_symlink_root(source, what="snapshot source")
    if source.exists() or source.is_symlink():
        if not stat.S_ISDIR(source.lstat().st_mode):
            raise IntegrityError(f"snapshot source is not a directory: {source}")
    for root, dirs, files in os.walk(source, followlinks=False):
        root_path = Path(root)
        at_root = root_path == source
        for dirname in list(dirs):
            path = root_path / dirname
            _reject_special_entry(path, context="candidate snapshot")
            if dirname in exclude:
                dirs.remove(dirname)
        for filename in files:
            path = root_path / filename
            _reject_special_entry(path, context="candidate snapshot")
            if filename in exclude or (at_root and filename in exclude_root):
                continue
            if path.suffix.lower() in exclude_suffixes:
                continue
            if path.relative_to(source).as_posix() in exclude_relative:
                continue
            relative = path.relative_to(source)
            target = destination / relative
            _copy_file(path, target)
            hashes[relative.as_posix()] = _sha256(target)
    return hashes


def _write_readonly(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(0o444)


def _write_opencode_config(workspace: Path) -> None:
    _write_readonly(workspace / "opencode.jsonc", OPENCODE_PERMISSIONS)


def _write_worker_schema(workspace: Path) -> None:
    schema_path = Path(__file__).resolve().parents[2] / "schemas" / "worker-result.schema.json"
    if not schema_path.exists():
        raise SetupError("worker-result.schema.json is missing from ARENA_ROOT")
    _write_readonly(workspace / "worker-result.schema.json", schema_path.read_text(encoding="utf-8"))


def _hash_prepared(workspace: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for root, dirs, files in os.walk(workspace, followlinks=False):
        rel_root = Path(root).relative_to(workspace)
        at_root = not rel_root.parts
        if rel_root.parts and rel_root.parts[0] == "output":
            dirs[:] = []
            continue
        for dirname in list(dirs):
            # CR-001: hash via lstat only — a FIFO or symlink planted where a
            # prepared file was must fail closed, never hang the runner.
            _reject_special_entry(Path(root) / dirname, context="prepared workspace")
            if at_root and dirname == "output":
                dirs.remove(dirname)
        for filename in files:
            path = Path(root) / filename
            _reject_special_entry(path, context="prepared workspace")
            hashes[path.relative_to(workspace).as_posix()] = _sha256(path)
    return hashes


def _verify_prepared(workspace: PreparedWorkspace) -> None:
    if not workspace.prepared_hashes:
        return
    actual = _hash_prepared(workspace.cwd)
    # RC13-12: every PREPARED file must still exist unchanged. A worker's
    # scratch file outside output/ (for example build/make_result.py) does not
    # alter the frozen inputs and must not invalidate an otherwise valid
    # result. The input tree itself stays closed: added/removed files there are
    # still refused, so a worker cannot inject or remove source evidence.
    for relative, expected in workspace.prepared_hashes.items():
        if actual.get(relative) != expected:
            raise IntegrityError(
                f"worker prepared input changed or disappeared during run: {relative}"
            )
    prepared_inputs = {
        relative for relative in workspace.prepared_hashes
        if relative == "input" or relative.startswith("input/")
    }
    actual_inputs = {
        relative for relative in actual
        if relative == "input" or relative.startswith("input/")
    }
    if actual_inputs != prepared_inputs:
        raise IntegrityError("worker added or removed an input file during run")


def _grant_current_user(path: Path) -> None:
    """Windows: add an explicit inheritable ACE for the invoking user.

    ``tempfile.mkdtemp`` and ``mkdir(mode=...)`` write explicit DACLs that can
    omit the current user and the Codex sandbox principals. Files then become
    unreadable for whichever side did not create them: the codex worker cannot
    write ``output/``, or the runner cannot read the worker's ``result.json``.
    Granting the user with (OI)(CI) keeps every child inheriting readable access.
    """
    domain = os.environ.get("USERDOMAIN", "")
    user = os.environ.get("USERNAME", "")
    if not user:
        return
    principal = f"{domain}\\{user}" if domain else user
    try:
        subprocess.run(
            ["icacls", str(path), "/grant:r", f"{principal}:(OI)(CI)F"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass  # best effort; a remaining ACL gap surfaces as a worker failure


def _private_mkdir(path: Path, *, parents: bool = False, exist_ok: bool = False) -> None:
    """Create a workspace directory without breaking Windows sandbox ACL inheritance.

    On POSIX the 0o700 mode is enforced. On Windows ``mkdir(mode=...)`` writes an
    explicit DACL (SYSTEM/Administrators/OWNER RIGHTS only, inheritance disabled),
    which excludes sandbox principals and the current user. Inherit the parent
    ACLs instead and add an explicit user grant so codex can write and the runner
    can read back what codex wrote.
    """
    if os.name == "nt":
        path.mkdir(parents=parents, exist_ok=exist_ok)
        _grant_current_user(path)
    else:
        path.mkdir(parents=parents, exist_ok=exist_ok, mode=0o700)


def _new_workspace_root(config: ArenaConfig) -> Path:
    configured = getattr(config, "workspace_root", None)
    if configured:
        base = Path(configured).expanduser()
        if not base.is_absolute():
            raise IntegrityError("configured workspace_root must be absolute")
        _private_mkdir(base, parents=True, exist_ok=True)
        root = base / f"arena-{secrets.token_hex(8)}"
        _private_mkdir(root)
        return root
    root = Path(tempfile.mkdtemp(prefix="arena-"))
    root.chmod(0o700)
    if os.name == "nt":
        # mkdtemp writes a 0700-styled explicit DACL; restore readable inheritance.
        _grant_current_user(root)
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
            _private_mkdir(workspace)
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
            _private_mkdir(workspace / "output")
            prepared = _hash_prepared(workspace)
            archive_dir = _archive_worker_dir(run_dir, worker_id)
            workspaces[worker_id] = PreparedWorkspace(
                worker_id=worker_id,
                cwd=workspace,
                archive_dir=archive_dir,
                workspace_type="Document",
                task_sha256=task_hash,
                source_root=source,
                source_snapshot=manifest,
                prepared_hashes=prepared,
            )
        return workspaces
    except Exception:
        shutil.rmtree(workspace_root, ignore_errors=True)
        raise


def _git(repo: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True, env=env)


def _run_with_group_timeout(argv: list[str], cwd: Path, env: dict[str, str], timeout: int) -> subprocess.CompletedProcess:
    process = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        from .process import terminate_process_group

        terminate_process_group(process.pid, reap=lambda: process.wait(timeout=1))
        stdout, stderr = process.communicate()
        raise subprocess.TimeoutExpired(argv, timeout, output=stdout, stderr=stderr)
    return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def _repo_status(repo: Path) -> str:
    return _git(repo, "status", "--porcelain").stdout.strip()


def _source_fingerprint(repo: Path) -> str:
    parts = [
        _repo_status(repo),
        _git(repo, "diff", "--binary").stdout,
        _git(repo, "diff", "--cached", "--binary").stdout,
    ]
    # CR-020: ``-z`` + NUL splitting — without it git quotes non-ASCII paths
    # (\"\\346\\226\\260...\") and both the fingerprint and the sensitive-suffix
    # check see a mangled name instead of the real one.
    for relative in _git(repo, "ls-files", "--others", "-z").stdout.split("\x00"):
        if not relative:
            continue
        path = repo / relative
        if path.is_file() and not path.is_symlink():
            parts.append(f"{relative}:{_sha256(path)}")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def prepare_build_workspaces(
    run_dir: str | Path,
    repo: str | Path,
    config: ArenaConfig,
    task_text: str,
    allow_dirty: bool = False,
) -> dict[str, PreparedWorkspace]:
    repo = Path(repo).resolve()
    run_dir = Path(run_dir)
    source_status = _repo_status(repo)
    if source_status and not allow_dirty:
        raise IntegrityError("Build source repository is dirty")
    source_fingerprint = _source_fingerprint(repo)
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
                for runner_file in RUNNER_OWNED_FILES:
                    candidate = workspace / runner_file
                    if candidate.exists():
                        raise SetupError(f"runner-owned path collides with tracked path: {runner_file}")
                _write_readonly(workspace / "TASK.md", task_text)
                _write_opencode_config(workspace)
                _write_worker_schema(workspace)
                _private_mkdir(workspace / "output")
                if config.bootstrap_argv:
                    env = build_workspace_env(config, workspace)
                    proc = _run_with_group_timeout(
                        config.bootstrap_argv,
                        workspace,
                        env,
                        config.timeouts.setup,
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
                    source_snapshot={"head": head, "clean": not bool(source_status), "status": source_status, "fingerprint": source_fingerprint},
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
            _git(repo, "add", "-N", "-f", "--", *untracked, env=env)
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
        _verify_prepared(workspace)
        current = document_manifest(workspace.source_root)
        if current != workspace.source_snapshot:
            raise IntegrityError("Document source changed during run")
        # CR-001: the workspace and its output container are never allowed to
        # be symlinks — os.walk would follow the symlinked ROOT itself and copy
        # an arbitrary host directory into the frozen snapshot.
        _reject_symlink_root(workspace.cwd, what="workspace")
        source = workspace.cwd / "output"
        _reject_symlink_root(source, what="workspace output")
        if source.exists() or source.is_symlink():
            if not stat.S_ISDIR(source.lstat().st_mode):
                raise IntegrityError(f"workspace output is not a directory: {source}")
        if not source.exists():
            source.mkdir()
        snapshot_dir = workspace.archive_dir / "snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        snapshot_dir.mkdir(parents=True, mode=0o700)
        hashes = _copy_tree(source, snapshot_dir)
    else:
        current_head = _git(workspace.source_root, "rev-parse", "HEAD").stdout.strip()
        expected_status = workspace.source_snapshot.get("status", "")
        expected_fingerprint = workspace.source_snapshot.get("fingerprint", "")
        if (
            current_head != workspace.source_head
            or _repo_status(workspace.source_root) != expected_status
            or (expected_fingerprint and _source_fingerprint(workspace.source_root) != expected_fingerprint)
        ):
            raise IntegrityError("Build source repository changed during run")
        for output_file in (workspace.cwd / "output").glob("**/*"):
            if output_file.is_file() and output_file.relative_to(workspace.cwd / "output").as_posix() not in OUTPUT_ALLOWED_FILES:
                raise IntegrityError(f"unexpected file in output/: {output_file.name}")
        # CR-020: ``-z`` + NUL splitting so non-ASCII (e.g. Chinese) untracked
        # names keep their real path — the quoted form bypassed the
        # SENSITIVE_SUFFIXES screen and broke the diff/snapshot path matching.
        raw_untracked = [
            relative
            for relative in _git(workspace.cwd, "ls-files", "--others", "-z").stdout.split("\x00")
            if relative
        ]
        workspace.untracked_files = [
            relative
            for relative in raw_untracked
            if relative not in RUNNER_OWNED_FILES
            and relative != "evidence"
            and not relative.startswith("evidence/")
            and not relative.startswith("output/")
            and "__pycache__/" not in relative
            and not relative.endswith(".pyc")
        ]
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
        workspace.diff_path.write_text(diff, encoding="utf-8", newline="\n")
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
                "Makefile",
                "makefile",
                "CMakeLists.txt",
                "conftest.py",
                ".github",
                "scripts",
            ],
        )
        workspace.test_diff_path = workspace.archive_dir / "test-changes.patch"
        workspace.test_diff_path.write_text(test_diff, encoding="utf-8", newline="\n")
        snapshot_dir = workspace.archive_dir / "snapshot"
        if snapshot_dir.exists():
            shutil.rmtree(snapshot_dir)
        snapshot_dir.mkdir(parents=True, mode=0o700)
        hashes = _copy_tree(
            workspace.cwd,
            snapshot_dir,
            exclude={".git", "__pycache__", ".pytest_cache", ".mypy_cache", "evidence"},
            exclude_root=RUNNER_OWNED_FILES | {"opencode.jsonc"},
            exclude_suffixes={".pyc"},
            exclude_relative={"output/last-message.txt"},
        )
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
        env = build_workspace_env(config, repo)
        proc = _run_with_group_timeout(
            config.acceptance_argv,
            repo,
            env,
            config.timeouts.verification,
        )
        tests_modified = bool(
            workspace.test_diff_path
            and workspace.test_diff_path.exists()
            and workspace.test_diff_path.read_text(errors="replace", encoding="utf-8").strip()
        )
        return {
            "status": "PASSED" if proc.returncode == 0 else "FAILED",
            "passed": proc.returncode == 0,
            "returncode": proc.returncode,
            "stdout_tail": proc.stdout[-16_000:],
            "stderr_tail": proc.stderr[-16_000:],
            "acceptance_argv": config.acceptance_argv,
            "tests_modified": tests_modified,
            "tests_modified_review_required": tests_modified,
        }
    except subprocess.TimeoutExpired:
        return {"status": "TIMEOUT", "passed": False, "reason": "verification_timeout"}
    except Exception as exc:
        return {"status": "ERROR", "passed": False, "reason": str(exc)}
    finally:
        shutil.rmtree(verification_root, ignore_errors=True)


def content_input_hash(input_path: Path, *, workspace_type: str = "Document") -> str:
    """C-T01: content-only input hash — identical inputs at different paths
    produce the same hash. Document: canonical sorted (rel_path, sha256)
    over the input tree (paths excluded from the hash itself); Build: the
    git HEAD + tree hash. Never the absolute local path.

    CR-026: the Document walk is aligned with ``document_manifest`` — the
    same ``_is_excluded_input`` exclusions (so the plan hash covers exactly
    the files the evidence manifest freezes), symlink rejection, streaming
    SHA-256 (no whole-file reads) and POSIX relative separators.
    """
    input_path = Path(input_path)
    if workspace_type == "Build" and (input_path / ".git").exists():
        head = subprocess.run(
            ["git", "-C", str(input_path), "rev-parse", "HEAD"],
            capture_output=True, text=True, check=False,
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "-C", str(input_path), "rev-parse", "HEAD^{tree}"],
            capture_output=True, text=True, check=False,
        ).stdout.strip()
        return hashlib.sha256(f"{head}:{tree}".encode()).hexdigest()
    entries = []
    for path in sorted(input_path.rglob("*")):
        if path.is_symlink():
            raise IntegrityError(f"symlink is not allowed in the input tree: {path}")
        if _is_excluded_input(path):
            continue
        if path.is_file():
            entries.append((path.relative_to(input_path).as_posix(), _sha256(path)))
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
