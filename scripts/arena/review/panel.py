"""BB02: judge panel selection and independence (spec line 23).

Panels pick judges by budget (Rule / Evidence-Domain / Red Team / Chief);
each judge scores independently with an order seed, over a shared frozen
baseline, under a frozen rubric. No simple averaging, no majority voting: a
veto binds and identity leaks mark the review compromised without overriding
the original verdict.
"""
from __future__ import annotations

from typing import Any

PANEL_ROLES = ("rule", "evidence_domain", "red_team", "chief")


def select_panel(budget: dict[str, Any], *, roles: list[str] | None = None) -> list[str]:
    """Choose panel roles within budget; defaults to the available roles."""
    chosen = roles or list(PANEL_ROLES)
    return [role for role in chosen if role in PANEL_ROLES][: max(budget.get("judges", 4), 1)]


def panel_report(reviews: list[dict]) -> dict:
    """Aggregate without averaging/voting: vetoes bind, divergences stay visible."""
    veto_hit = any(review.get("veto") for review in reviews)
    scores = {
        role: review.get("scores", {})
        for role, review in ((r.get("role"), r) for r in reviews)
    }
    return {
        "judges": [review.get("role") for review in reviews],
        "veto_hit": veto_hit,
        "compromised": any(review.get("identity_leak") for review in reviews),
        "scores": scores,
        "note": "no simple averaging or majority voting; veto binds",
    }
