"""BB02 / RC09: the ONE frozen review role plan and panel independence.

The four panel DUTIES are fixed (Rule / Evidence-Domain / Red Team / Chief),
but they are not four shallow judge calls. ``deep_role_plan`` is the single
plan every Deep executor consumes: which node runs which duty, its
dependencies, whether it is required, and how many logical/API/CLI/tool calls
and how much wall time it may reserve. The Rule duty is deterministic, the Red
Team duty is the two challengers, Evidence-Domain is ONE batch over the
post-correction ClaimSnapshot, and Chief is ONE arbitration call.

No simple averaging, no majority voting: a veto binds and identity leaks mark
the review compromised without overriding the original verdict.
"""
from __future__ import annotations

from typing import Any

PANEL_ROLES = ("rule", "evidence_domain", "red_team", "chief")
DEEP_ROLE_PLAN_VERSION = "arena.review.deep-plan/2.0"
STANDARD_ROLE_PLAN_VERSION = "arena.review.standard-plan/2.0"

#: Deep reserves at most this many worker slots. The plan is canonical (not
#: derived from whichever CLIs happen to be enabled), so CLI/Web/Skill preview
#: the SAME plan hash; actual adapter bindings are recorded beside it.
MAX_DEEP_WORKERS = 4


def standard_role_plan(strategy: str) -> dict[str, Any]:
    """The canonical Standard plan (one deterministic review + one batch)."""
    workers = {"direct": 1, "review": 2, "race": 4, "team": 4, "hybrid": 4}.get(strategy, 4)
    nodes = [
        {
            "node_id": f"worker-{index}",
            "role": "worker",
            "duty": "candidate",
            "dependencies": [],
            "candidate_group": "shared-baseline",
            "adapter": "worker_cli",
            "required": True,
            "reserve": {"logical": 1, "api": 1, "cli": 1, "tool": 0, "wall_seconds": 3600},
        }
        for index in range(1, workers + 1)
    ]
    if strategy != "direct":
        nodes.append({
            "node_id": "evidence-domain",
            "role": "evidence_domain",
            "duty": "one batch over the frozen ClaimSnapshot",
            "dependencies": [node["node_id"] for node in nodes],
            "candidate_group": "shared-baseline",
            "adapter": "judge_http_api",
            "required": True,
            "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 900},
        })
    planned = sum(node["reserve"]["logical"] for node in nodes)
    return {
        "version": STANDARD_ROLE_PLAN_VERSION,
        "strategy": strategy,
        "review_depth": "Standard",
        "max_workers": workers,
        "nodes": nodes,
        "planned_logical_calls": planned,
        "hard_cap": planned + 1,
        "reserve": {
            "logical": 1,
            "reason": "only for an explicitly authorized necessary role (never automatic)",
        },
        "termination": {
            "complete": "all required nodes produced usable output",
            "incomplete": "any required node missing/failed/uncovered, or the frozen cap is reached",
        },
    }


def deep_role_plan(strategy: str) -> dict[str, Any]:
    """The canonical Deep plan: at most 11 logical calls with 4 workers.

    4 workers + <=1 baseline + 2 challengers + <=1 correction + 1
    Evidence/Domain + 1 Chief + <=1 synthesis = 11, plus ONE reserve that is
    only usable with an explicit necessity record. Tool continuations charge
    API/tool quota, never a second logical role call.
    """
    workers = 2 if strategy == "review" else MAX_DEEP_WORKERS
    nodes: list[dict[str, Any]] = []
    for index in range(1, workers + 1):
        nodes.append({
            "node_id": f"worker-{index}",
            "role": "worker",
            "duty": "candidate",
            "dependencies": [],
            "candidate_group": "shared-baseline",
            "adapter": "worker_cli",
            "required": True,
            "reserve": {"logical": 1, "api": 1, "cli": 1, "tool": 0, "wall_seconds": 5400},
        })
    nodes.append({
        "node_id": "baseline",
        "role": "baseline",
        "duty": "optional input-only baseline proposal (never verified truth)",
        "dependencies": [],
        "candidate_group": "input-only",
        "adapter": "judge_http_api",
        "required": False,
        "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 600},
    })
    nodes.append({
        "node_id": "challenger-1",
        "role": "red_team",
        "duty": "independent challenge batch over Top-K",
        "dependencies": [node["node_id"] for node in nodes if node["role"] == "worker"] + ["baseline"],
        "candidate_group": "shared-baseline",
        "adapter": "judge_http_api",
        "required": True,
        "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 900},
    })
    nodes.append({
        "node_id": "challenger-2",
        "role": "red_team",
        "duty": "independent challenge batch over Top-K",
        "dependencies": ["challenger-1"],
        "candidate_group": "shared-baseline",
        "adapter": "judge_http_api",
        "required": True,
        "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 900},
    })
    nodes.append({
        "node_id": "correction",
        "role": "correction",
        "duty": "at most one consolidated correction (new evidence required)",
        "dependencies": ["challenger-1", "challenger-2"],
        "candidate_group": "shared-baseline",
        "adapter": "judge_http_api",
        "required": False,
        "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 900},
    })
    nodes.append({
        "node_id": "evidence-domain",
        "role": "evidence_domain",
        "duty": "ONE per-claim L3/L4 batch over the post-correction snapshot",
        "dependencies": ["correction"],
        "candidate_group": "shared-baseline",
        "adapter": "judge_http_api",
        "required": True,
        "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 900},
    })
    nodes.append({
        "node_id": "chief",
        "role": "chief",
        "duty": "ONE evidence-based arbitration batch",
        "dependencies": ["challenger-1", "challenger-2", "evidence-domain"],
        "candidate_group": "shared-baseline",
        "adapter": "judge_http_api",
        "required": True,
        "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 900},
    })
    nodes.append({
        "node_id": "synthesis",
        "role": "synthesis",
        "duty": "optional narrative synthesis (delivery assembly is deterministic)",
        "dependencies": ["chief"],
        "candidate_group": "shared-baseline",
        "adapter": "judge_http_api",
        "required": False,
        "reserve": {"logical": 1, "api": 1, "cli": 0, "tool": 0, "wall_seconds": 600},
    })
    planned = sum(node["reserve"]["logical"] for node in nodes)
    return {
        "version": DEEP_ROLE_PLAN_VERSION,
        "strategy": strategy,
        "review_depth": "Deep",
        "max_workers": workers,
        "nodes": nodes,
        "planned_logical_calls": planned,
        "hard_cap": planned + 1,
        "reserve": {
            "logical": 1,
            "reason": "only for an explicitly authorized necessary role at planning time; "
                      "never an automatic cap expansion",
        },
        "termination": {
            "complete": "worker quorum + both challengers + Evidence/Domain + Chief all produced usable output",
            "incomplete": "any required node missing/failed/uncovered, or the frozen cap is reached",
        },
    }


def select_panel(budget: dict[str, Any], *, roles: list[str] | None = None) -> list[str]:
    """Legacy role selector kept for callers that only need the four duties.

    RC09 removed the four-scorecard loop from Deep; the production plan is
    ``deep_role_plan``. This helper no longer stands for four AI calls.
    """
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
