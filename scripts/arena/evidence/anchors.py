"""Anchor dictionary: stable ids, content-bound excerpts, conservative resolution.

``anchor_id`` is derived from ``file_id + locator_type + canonical locator
payload`` so re-running the same extractor over the same snapshot reproduces
identical ids. Stable only within one ``input_snapshot_id + extractor_version``;
no claim of cross-snapshot stability.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Iterable

CONTENT_HASH_ALGORITHM = "sha256"


def canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def file_id(relative_path: str) -> str:
    return "F" + hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:16]


def anchor_id(*, file_id: str, locator_type: str, locator_payload: dict) -> str:
    canonical_source = canonical(
        {"file_id": file_id, "locator_type": locator_type, "locator_payload": locator_payload}
    )
    return "A" + hashlib.sha256(canonical_source.encode("utf-8")).hexdigest()[:16]


def content_hash(excerpt_or_value: str) -> str:
    return hashlib.sha256((excerpt_or_value or "").encode("utf-8")).hexdigest()


def build_anchor_dictionary(
    sources: Iterable[dict],
    *,
    input_snapshot_id: str,
    extractor_version: str,
) -> dict[str, dict]:
    """Turn parsed anchor sources into the frozen anchor dictionary.

    Each source: ``{file_id, locator_type, locator_payload, excerpt_or_value,
    source_hash}``. Unknown locator types are rejected (fail closed).
    """
    anchors: dict[str, dict] = {}
    for source in sources:
        locator_type = source.get("locator_type")
        if locator_type not in {"text", "csv", "docx", "xlsx", "pdf"}:
            raise ValueError(f"unsupported anchor locator type: {locator_type!r}")
        locator_payload = source["locator_payload"]
        key = anchor_id(
            file_id=source["file_id"], locator_type=locator_type, locator_payload=locator_payload
        )
        excerpt = source.get("excerpt_or_value")
        anchor = {
            "anchor_id": key,
            "file_id": source["file_id"],
            "input_snapshot_id": input_snapshot_id,
            "source_hash": source["source_hash"],
            "locator_type": locator_type,
            "locator_payload": locator_payload,
            "content_hash": content_hash(excerpt) if excerpt is not None else None,
            "extractor_version": extractor_version,
            "verification": "unverified",
            "excerpt_or_value": excerpt,
        }
        if key in anchors:
            raise ValueError(f"anchor id collision after derivation: {key}")
        anchors[key] = anchor
    return anchors


MAX_VIEW_BYTES = 2 * 1024 * 1024


def render_readable_view(view_dir: Path, sources: Iterable[dict]) -> dict[str, Path]:
    """Copy readable renderings of each anchored file into ``<view_dir>/<file_id>``.

    Text/markdown render verbatim; csv rows render with line numbers. The view
    is a convenience rendering only; the authoritative copy is the frozen input.
    Views are run-side evidence artifacts: 0600 and capped at 2 MiB (§7).
    """
    view_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    written: dict[str, Path] = {}
    for source in sources:
        kind = source.get("view_kind") or "text"
        suffix = ".md" if kind in {"text", "markdown"} else ".csv"
        destination = view_dir / f"{source['file_id']}{suffix}"
        if destination.exists():
            continue
        text = source["text"]
        encoded = text.encode("utf-8")
        if len(encoded) > MAX_VIEW_BYTES:
            text = encoded[:MAX_VIEW_BYTES].decode("utf-8", errors="replace")
            source.setdefault("coverage_limitations", []).append(
                f"readable view truncated at {MAX_VIEW_BYTES} bytes"
            )
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        destination.write_text(text, encoding="utf-8")
        os.chmod(destination, 0o600)
        written[f"{source['file_id']}{suffix}"] = destination
    return written


def resolve_anchor(anchors: dict[str, dict], anchor_id_: str) -> dict | None:
    """Exact-match lookup only; ambiguous or unknown ids never auto-resolve."""
    if not isinstance(anchor_id_, str) or not anchor_id_.startswith("A"):
        return None
    anchor = anchors.get(anchor_id_)
    if anchor is None:
        return None
    return dict(anchor)


def make_evidence_ref(
    anchor: dict,
    *,
    input_snapshot_id: str,
    excerpt: str | None = None,
    artifact_id: str | None = None,
    extractor_version: str | None = None,
) -> dict[str, Any]:
    """Build an evidence ref bound to one anchor (never to a guessed position)."""
    locator_payload = dict(anchor["locator_payload"])
    excerpt_value = excerpt if excerpt is not None else anchor.get("excerpt_or_value")
    location = canonical(
        {
            "input_snapshot_id": input_snapshot_id,
            "anchor_id": anchor["anchor_id"],
            "locator_type": anchor["locator_type"],
            "locator_payload": locator_payload,
        }
    )
    return {
        "ref_id": "E" + hashlib.sha256(location.encode("utf-8")).hexdigest()[:16],
        "anchor_id": anchor["anchor_id"],
        "artifact_id": artifact_id or anchor["file_id"],
        "input_snapshot_id": input_snapshot_id,
        "source_hash": anchor["source_hash"],
        "locator_type": anchor["locator_type"],
        "locator_payload": locator_payload,
        "excerpt_or_value": excerpt_value,
        "extractor_version": extractor_version or anchor["extractor_version"],
        "verification": "unverified",
    }
