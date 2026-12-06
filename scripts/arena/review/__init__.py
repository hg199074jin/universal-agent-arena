"""Review 1+1 (BA03): independent Rule Judge + Evidence/Domain Judge.

Review runs after candidates are frozen and is a precondition for verdict
freeze under ``strategy=review`` (R11a). Judges are deterministic over the
frozen evidence snapshot + rubric; budgets (max_judge_requests /
max_tool_rounds for MODEL rounds, max_ref_checks for local deterministic
checks) bound the work and exceeded budgets become REVIEW_INCOMPLETE — never
retries, never silent truncation.
"""
from .rubric import DEFAULT_DIMENSIONS, build_rubric, validate_rubric
from .rule import run_rule_judge
from .evidence import run_evidence_judge, run_review, review_required

__all__ = [
    "DEFAULT_DIMENSIONS",
    "build_rubric",
    "validate_rubric",
    "run_rule_judge",
    "run_evidence_judge",
    "run_review",
    "review_required",
]
