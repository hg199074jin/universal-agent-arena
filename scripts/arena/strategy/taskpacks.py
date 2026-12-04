"""C03: pack injection — worker instructions/rubric/templates from a pack.

Oracle data (oracle/) is sealed: never included in worker prompts; a leak
negative test asserts isolation (Tier2 holds the only authorized path).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class PackInjectionError(RuntimeError):
    pass


def pack_worker_view(pack_dir: Path, *, excluded_dirs: tuple[str, ...] = ("oracle", ".git")) -> dict[str, Any]:
    """The worker-visible pack content: task template, instructions, rubric,
    fixtures, templates — NEVER oracle/, golden-cases stays reserved."""
    pack_dir = Path(pack_dir)
    if not (pack_dir / "pack.yaml").is_file():
        raise PackInjectionError("pack.yaml missing")
    doc = json.loads((pack_dir / "pack.yaml").read_text())
    view: dict[str, Any] = {
        "pack_id": doc.get("id"),
        "version": doc.get("version"),
        "rubric": doc.get("rubric"),
        "evidence_rules": doc.get("evidence_rules"),
        "assertions": doc.get("assertions"),
    }
    task_template = (pack_dir / "task-template.md").read_text() if (pack_dir / "task-template.md").is_file() else ""
    worker_instructions = (pack_dir / "worker-instructions.md").read_text() if (pack_dir / "worker-instructions.md").is_file() else ""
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
    return [
        str(path.relative_to(base))
        for path in sorted(base.rglob("*"))
        if path.is_file() and not any(part in excluded for part in path.relative_to(base).parts)
    ]


def _scan_for_oracle_leak(view: dict[str, Any]) -> list[str]:
    leak_markers = []
    for key in ("task_template", "worker_instructions"):
        text = view.get(key) or ""
        if "Sealed oracle data" in text or "oracle-content:" in text:
            # Only real oracle CONTENT leaks; an instruction that says
            # "do not read oracle" is guidance, not a leak.
            leak_markers.append(key)
    return leak_markers
