"""BB02: Top-K dispute selection + two single-round challengers."""
from __future__ import annotations

from typing import Any


def select_top_k(positions: list[dict[str, Any]], *, top_k: int = 5) -> list[dict[str, Any]]:
    """Deterministic Top-K selection by materiality then position order."""
    ordered = sorted(positions, key=lambda item: (item.get("materiality_rank", 99), item["position"]))
    return ordered[: max(top_k, 0)]


def challenge_round(dispute: dict, *, challenger_count: int = 2) -> dict:
    """One single round of challenges per dispute (no multi-round ping-pong)."""
    dispute = dict(dispute)
    dispute["challenges"] = [
        {"challenger": f"challenger-{index + 1}", "round": 1} for index in range(challenger_count)
    ]
    dispute["challenge_rounds"] = 1
    return dispute
