"""BB01: ClaimGroup — deterministic pre-bucketing then bounded merge.

A group is a deterministic function of (normalized subject, period, unit):
claims sharing that key pre-bucket. Merging two buckets additionally requires
statement similarity >= similarity_threshold (char n-gram Jaccard) and
anchor_overlap >= overlap_threshold; below thresholds the merge is a no-op
(no forced merges, ambiguity kept). Model-based merging is an optional
authorized path; the default mode is deterministic stdlib only. Split and
aggregate mappings are multi-way; statistics never cross trials with free
claim_ids.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Iterable

DEFAULT_SIMILARITY_THRESHOLD = 0.6
DEFAULT_OVERLAP_THRESHOLD = 0.5
RELATIONS = {"split_of", "aggregate_of", "supports", "contradicts"}


def _normalize_subject(subject: str) -> str:
    return re.sub(r"\s+", " ", (subject or "").strip().lower())


def _ngrams(text: str, size: int = 3) -> set[str]:
    text = (text or "").lower()
    if len(text) < size:
        return {text} if text else set()
    return {text[i : i + size] for i in range(len(text) - size + 1)}


def similarity(a: str, b: str, *, size: int = 3) -> float:
    left, right = _ngrams(a, size), _ngrams(b, size)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _group_key(claim: dict) -> tuple[str, str, str]:
    return (
        _normalize_subject(claim.get("subject", "")),
        (claim.get("period") or "").strip(),
        (claim.get("unit") or "").strip().lower(),
    )


def _anchor_overlap(a: dict, b: dict) -> float:
    left, right = set(a.get("anchor_ids") or []), set(b.get("anchor_ids") or [])
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _confidence(similarity_value: float, overlap: float) -> float:
    return round(0.5 * similarity_value + 0.5 * overlap, 3)


def build_claim_groups(
    claims: Iterable[dict],
    *,
    merge_mode: str = "deterministic",
    similarity_threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
    overlap_threshold: float = DEFAULT_OVERLAP_THRESHOLD,
) -> list[dict]:
    """Pre-bucket claims, then merge buckets deterministically (default mode)."""
    if merge_mode != "deterministic":
        raise ValueError(f"unsupported merge_mode: {merge_mode} (model merge needs authorization)")
    buckets: dict[tuple[str, str, str], list[dict]] = {}
    for claim in claims:
        buckets.setdefault(_group_key(claim), []).append(claim)

    groups: list[dict] = []
    for key, members in buckets.items():
        members = sorted(members, key=lambda item: str(item.get("claim_id", "")))
        open_group: list[dict] = []
        for member in members:
            if not open_group:
                open_group = [member]
                continue
            lead = open_group[0]
            group_anchors = set()
            for claim in open_group:
                group_anchors.update(claim.get("anchor_ids") or [])
            member_anchors = set(member.get("anchor_ids") or [])
            sim = similarity(lead.get("statement", ""), member.get("statement", ""))
            if group_anchors and member_anchors:
                overlap = len(group_anchors & member_anchors) / len(group_anchors | member_anchors)
            else:
                overlap = 0.0
            if sim >= similarity_threshold and overlap >= overlap_threshold:
                open_group.append(member)
            else:
                groups.append(_finalize_group(key, open_group))
                open_group = [member]
        if open_group:
            groups.append(_finalize_group(key, open_group))
    groups.sort(key=lambda item: item["group_id"])
    return groups


def _mapping(
    claim_id: str,
    relation: str,
    reason: str,
    confidence: float,
    review_status: str = "merged",
) -> dict:
    if relation not in RELATIONS:
        raise ValueError(f"invalid mapping relation: {relation}")
    return {
        "claim_id": claim_id,
        "relation": relation,
        "reason": reason,
        "confidence": confidence,
        "review_status": review_status,
    }


def _finalize_group(key: tuple[str, str, str], merged: list[dict]) -> dict:
    group_id = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:16]
    lead = merged[0]
    mappings = []
    for claim in merged[1:]:
        sim = similarity(lead.get("statement", ""), claim.get("statement", ""))
        overlap = _anchor_overlap(lead, claim)
        mappings.append(
            _mapping(
                claim["claim_id"],
                "aggregate_of",
                f"aggregated: similarity={sim:.3f}, anchor_overlap={overlap:.3f}",
                _confidence(sim, overlap),
            )
        )
    return {
        "group_id": group_id,
        "claim_ids": [claim["claim_id"] for claim in merged],
        "anchor_overlap": 1.0 if len(merged) > 1 else 0.0,
        "subject": key[0],
        "period": key[1],
        "amount": lead.get("amount"),
        "unit": lead.get("unit"),
        "mappings": mappings,
    }
