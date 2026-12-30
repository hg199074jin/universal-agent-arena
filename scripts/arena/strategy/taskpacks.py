"""C03: pack injection — worker instructions/rubric/templates from a pack.

Oracle data (oracle/) is sealed: never included in worker prompts; a leak
negative test asserts isolation (Tier2 holds the only authorized path).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any


class PackInjectionError(RuntimeError):
    pass


#: CR-008: sealed directories are filtered CASE-INSENSITIVELY — ``Oracle/``
#: must be treated exactly like ``oracle/`` on case-insensitive filesystems,
#: where the two names address the same directory.
SEALED_OR_RESERVED_DIRS = {"oracle", "golden-cases", ".git"}


def _is_sealed_part(part: str) -> bool:
    return part.casefold() in SEALED_OR_RESERVED_DIRS


def _check_regular_within(base: Path, path: Path) -> None:
    """lstat a pack file: refuse symlinks and anything escaping ``base``."""
    if path.is_symlink():
        raise PackInjectionError(f"symlink inside pack is not allowed: {path}")
    if not path.is_file():
        raise PackInjectionError(f"pack entry is not a regular file: {path}")
    if not path.resolve().is_relative_to(base.resolve()):
        raise PackInjectionError(f"pack path escapes the pack directory: {path}")


def pack_worker_view(pack_dir: Path, *, excluded_dirs: tuple[str, ...] = ("oracle", "golden-cases", ".git")) -> dict[str, Any]:
    """The worker-visible pack content: task template, instructions, rubric,
    fixtures, templates — NEVER oracle/ or golden-cases/ (sealed, filtered
    case-insensitively)."""
    from ..taskpacks.loader import parse_pack_yaml

    pack_dir = Path(pack_dir)
    if not (pack_dir / "pack.yaml").is_file():
        raise PackInjectionError("pack.yaml missing")
    doc = parse_pack_yaml((pack_dir / "pack.yaml").read_text(encoding="utf-8"))
    view: dict[str, Any] = {
        "pack_id": doc.get("id"),
        "version": doc.get("version"),
        "rubric": doc.get("rubric"),
        "evidence_rules": doc.get("evidence_rules"),
        "assertions": doc.get("assertions"),
    }
    for name in ("task-template.md", "worker-instructions.md"):
        source = pack_dir / name
        if source.is_file() or source.is_symlink():
            _check_regular_within(pack_dir, source)
    task_template = (pack_dir / "task-template.md").read_text(encoding="utf-8") if (pack_dir / "task-template.md").is_file() else ""
    worker_instructions = (pack_dir / "worker-instructions.md").read_text(encoding="utf-8") if (pack_dir / "worker-instructions.md").is_file() else ""
    view["task_template"] = task_template
    view["worker_instructions"] = worker_instructions
    view["fixtures"] = _relative_files(pack_dir / "fixtures", excluded_dirs)
    view["templates"] = _relative_files(pack_dir / "output-templates", excluded_dirs)
    leaked = _scan_for_oracle_leak(view)
    if leaked:
        raise PackInjectionError(f"oracle data leaked into worker view: {leaked}")
    return view


def _relative_files(base: Path, excluded: tuple[str, ...]) -> list[str]:
    if not base.is_dir():
        return []
    excluded_folded = {part.casefold() for part in excluded}
    files: list[str] = []
    resolved_base = base.resolve()
    for path in sorted(base.rglob("*")):
        relative = path.relative_to(base)
        if any(part.casefold() in excluded_folded for part in relative.parts):
            continue
        # CR-008: a symlink inside fixtures/ can point anywhere on the host;
        # worker-visible listings must only ever contain in-pack regular files.
        if path.is_symlink():
            raise PackInjectionError(f"symlink inside pack is not allowed: {path}")
        if path.is_file():
            if not path.resolve().is_relative_to(resolved_base):
                raise PackInjectionError(f"pack path escapes the pack directory: {path}")
            files.append(str(relative))
    return files


def _scan_for_oracle_leak(view: dict[str, Any]) -> list[str]:
    leak_markers = []
    for key in ("task_template", "worker_instructions"):
        text = view.get(key) or ""
        if "Sealed oracle data" in text or "oracle-content:" in text:
            # Only real oracle CONTENT leaks; an instruction that says
            # "do not read oracle" is guidance, not a leak.
            leak_markers.append(key)
    return leak_markers


def resolve_pack(root: Path, pack_ref: str) -> tuple[Path, dict]:
    """Resolve '<pack_id>[@<version>]' against runtime (<root>/packs) then
    built-in (<repo>/packs) packs; validate + freeze its hash.

    CR-008: the pack.yaml document is parsed with the strict pack parser
    (duplicate keys / non-JSON rejected) and its declared id/version must
    match the DIRECTORY it was found in; the registry lookup uses that
    directory identity, so a tampered pack.yaml can never be hash-verified
    against another pack's registration.
    """
    from ..taskpacks.loader import PackError, compute_pack_hash, load_acceptance_refs, parse_pack_yaml, validate_pack

    # R14: hard DISABLE switch — unvalidated packs never enter runs unless
    # the operator explicitly lifts it (fail-closed default off).
    import os

    if os.environ.get("ARENA_DISABLE_UNVALIDATED_PACKS", "0") == "1":
        raise PackInjectionError(
            "pack injection is hard-disabled (ARENA_DISABLE_UNVALIDATED_PACKS=1); "
            "an operator must validate and lift the switch"
        )
    if not isinstance(pack_ref, str) or not pack_ref.strip():
        raise PackInjectionError("pack_ref must be '<pack_id>[@<version>]'")
    pack_id, _, version = pack_ref.strip().partition("@")
    # User-controlled path segments must be simple names (no traversal).
    from ..taskpacks.loader import SIMPLE_NAME

    if not SIMPLE_NAME.fullmatch(pack_id):
        raise PackInjectionError(f"invalid pack id: {pack_id!r}")
    if version and not SIMPLE_NAME.fullmatch(version):
        raise PackInjectionError(f"invalid pack version: {version!r}")
    repo_packs = Path(__file__).resolve().parents[3] / "packs"
    for base, source in ((Path(root) / "packs", "runtime"), (repo_packs, "builtin")):
        pack_dir = base / pack_id
        if not pack_dir.is_dir():
            continue
        if version:
            candidate = pack_dir / version
            if not candidate.is_dir():
                continue
        else:
            versions = sorted(d for d in pack_dir.iterdir() if d.is_dir() and (d / "pack.yaml").is_file())
            if not versions:
                continue
            candidate = versions[-1]
        if not candidate.resolve().is_relative_to(base.resolve()):
            raise PackInjectionError(f"pack path escapes its base: {pack_ref!r}")
        try:
            doc = parse_pack_yaml((candidate / "pack.yaml").read_text(encoding="utf-8"))
            # The declared identity must equal the directory identity: a
            # copied/edited pack.yaml may not borrow another pack's name.
            if doc.get("id") != pack_id or doc.get("version") != candidate.name:
                raise PackError(
                    f"pack.yaml id/version {(doc.get('id'), doc.get('version'))!r} do not match "
                    f"the pack directory {(pack_id, candidate.name)!r}"
                )
            validate_pack(doc, candidate, source=source)
        except (PackError, ValueError, OSError) as exc:
            raise PackInjectionError(f"pack {pack_ref} is not usable: {exc}") from exc
        doc["pack_hash"] = compute_pack_hash(candidate)
        try:
            doc["acceptance"] = load_acceptance_refs(candidate, doc.get("acceptance_refs"))
        except PackError as exc:
            raise PackInjectionError(f"pack {pack_ref} acceptance is not usable: {exc}") from exc
        doc["source"] = source
        if source == "runtime":
            # S21: a registered pack is hash-verified on read. Tampered content
            # must never enter a run, even though the directory still exists.
            # CR-008: the registry is keyed by DIRECTORY identity
            # (pack_id, candidate.name) — not by whatever the document claims.
            from ..taskpacks.loader import pack_registry

            try:
                registered = pack_registry(Path(root)).get((pack_id, candidate.name))
            except PackError as exc:
                raise PackInjectionError(f"pack registry is unreadable: {exc}") from exc
            if registered is not None:
                if registered.get("pack_hash") != doc["pack_hash"]:
                    raise PackInjectionError(
                        f"registered pack {pack_ref} changed on disk; refusing it"
                    )
                if not registered.get("authorization_ref"):
                    raise PackInjectionError(
                        f"registered pack {pack_ref} has no authorization_ref in its "
                        "PACK_IMPORTED registration; refusing it"
                    )
        return candidate, doc
    raise PackInjectionError(f"pack not found: {pack_ref}")


def pack_hash_for_ref(root: Path, pack_ref: str | None) -> str | None:
    """The frozen hash a plan must cite for a selected pack (None when unused)."""
    if not pack_ref:
        return None
    return resolve_pack(Path(root), str(pack_ref))[1]["pack_hash"]


def pack_worker_files(pack_dir: Path) -> dict[str, bytes]:
    """Worker-visible pack files (contents). oracle/, golden-cases/ and .git/
    are NEVER included (sealed from worker workspaces, filtered
    case-insensitively); symlinks and out-of-pack paths are refused."""
    pack_dir = Path(pack_dir)
    view = pack_worker_view(pack_dir)
    files: dict[str, bytes] = {}
    for name in ("task-template.md", "worker-instructions.md"):
        source = pack_dir / name
        if source.is_file():
            _check_regular_within(pack_dir, source)
            files[name] = source.read_bytes()
    files["RUBRIC.md"] = (
        f"# Rubric\n\n{view.get('rubric') or ''}\n\n# Evidence rules\n\n{view.get('evidence_rules') or ''}\n\n# Assertions\n\n"
        + "\n".join(f"- {item}" for item in (view.get("assertions") or []))
        + "\n"
    ).encode()
    for subdir in ("fixtures", "output-templates"):
        base = pack_dir / subdir
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            relative = path.relative_to(base)
            if any(_is_sealed_part(part) for part in relative.parts):
                continue
            if path.is_file():
                _check_regular_within(pack_dir, path)
                files[str(path.relative_to(pack_dir))] = path.read_bytes()
    return files


def inject_pack_into_workspace(workspace_root: Path, files: dict[str, bytes]) -> list[str]:
    """Write the worker-visible pack files under <workspace>/pack/."""
    written: list[str] = []
    target_root = Path(workspace_root) / "pack"
    for rel, raw in files.items():
        destination = target_root / rel
        if not destination.resolve().is_relative_to(target_root.resolve()):
            raise PackInjectionError(f"pack file escapes the workspace: {rel}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(raw)
        written.append(rel)
    return written
