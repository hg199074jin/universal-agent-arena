"""Evidence ingest / anchor dictionary (BA01).

Reads from frozen prepared copies (never re-walks the live source root),
writes per-run evidence artifacts under ``runs/<id>/evidence/`` and copies
them into every worker workspace read-only (copy-only placement).
"""
from .ingest import EXTRACTOR_VERSION, EvidenceSnapshot, ingest_snapshot
from .anchors import build_anchor_dictionary, render_readable_view, resolve_anchor, make_evidence_ref, anchor_id
from .workspace_evidence import place_evidence

__all__ = [
    "EXTRACTOR_VERSION",
    "EvidenceSnapshot",
    "ingest_snapshot",
    "build_anchor_dictionary",
    "render_readable_view",
    "resolve_anchor",
    "make_evidence_ref",
    "anchor_id",
    "place_evidence",
]
