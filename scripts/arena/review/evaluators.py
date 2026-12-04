"""Phase R R08: the PRODUCTION judge evaluator for the Deep review chain.

Before this module the runner never wired a judge evaluator into
``run_deep_review`` — the HTTP judge adapter (R07) existed and was protocol-
tested, but the production chain always passed ``judge_evaluator=None`` and
Deep was permanently INCOMPLETE. This module closes that call chain:

- ``HttpJudgeEvaluator`` wraps the judge-only HTTP adapter and serves every
  real role through ONE protocol (``kind``): judge, challenger, correction,
  chief. Each call is one budgeted adapter request; the model text must be a
  JSON object matching the role schema — anything else fails CLOSED (``{}`` /
  empty lists), never a half-parsed verdict.
- ``resolve_judge_evaluator`` builds the evaluator from ``config.http_api``
  (endpoint/credential come from env at request time, never hardcoded). When
  the adapter is not configured — or is misconfigured/egress-unauthorized — it
  returns ``(None, reason)`` so the Deep chain stays honestly INCOMPLETE.

No model id, endpoint or credential is ever written here or logged; the
adapter already strips credentials from the workspace env and records
intent/result around every request.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

JUDGE_SCHEMA_HINT = (
    "Return ONLY a JSON object. "
    "judge: {scores:{<metric>:number}, evidence_refs:[anchor_id], rationale:str, veto?:bool}. "
    "challenger: {challenges:[{claim, counter_evidence_refs:[anchor_id], reason, suggestion, "
    "unresolved_reason|null}]} — challenge only what the evidence contradicts; otherwise return []. "
    "correction: {action:'withdraw'|'revise'|'lower_confidence'|'none', withdrawn_claims:[str], "
    "new_claims:[{statement, evidence_refs:[anchor_id]}], rationale}. A new claim must cite an "
    "evidence ref NOT used in the first round; withdrawing an error needs no new ref. "
    "chief: {resolutions:[{dispute_id, resolution:'accepted'|'rejected'|'amended'|'unresolved', "
    "reason, evidence_refs:[anchor_id], minority_opinion?}]} — decide on verifiable evidence, "
    "never by counting judge votes; cite the anchors that decide each dispute."
)


def _parse_json_object(text: str) -> dict:
    """Strict: the whole answer must be one JSON object (code fences allowed)."""
    if not isinstance(text, str) or not text.strip():
        return {}
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.strip("`")
        if stripped.lower().startswith("json"):
            stripped = stripped[4:]
    try:
        data = json.loads(stripped)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _str_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item.strip()]


def _validate_judge(data: dict) -> dict:
    raw = data.get("scores")
    scores = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            number = _number(value)
            if number is not None and isinstance(key, str):
                scores[key] = number
    rationale = data.get("rationale")
    return {
        "scores": scores,
        "score_source": "model" if scores else None,
        "evidence_refs": _str_list(data.get("evidence_refs")),
        "rationale": rationale if isinstance(rationale, str) and rationale.strip() else None,
        "veto": data.get("veto") is True,
    }


def _validate_challenger(data: dict) -> dict:
    challenges = []
    raw = data.get("challenges")
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            claim = item.get("claim")
            if not isinstance(claim, str) or not claim.strip():
                continue
            challenges.append({
                "claim": claim,
                "counter_evidence_refs": _str_list(item.get("counter_evidence_refs")),
                "reason": item.get("reason") if isinstance(item.get("reason"), str) else None,
                "suggestion": item.get("suggestion") if isinstance(item.get("suggestion"), str) else None,
                "unresolved_reason": (
                    item.get("unresolved_reason")
                    if isinstance(item.get("unresolved_reason"), str) else None
                ),
            })
    return {"challenges": challenges}


def _validate_correction(data: dict) -> dict:
    action = data.get("action")
    if action not in {"withdraw", "revise", "lower_confidence", "none"}:
        action = "none"
    new_claims = []
    raw = data.get("new_claims")
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            statement = item.get("statement")
            if not isinstance(statement, str) or not statement.strip():
                continue
            new_claims.append({
                "statement": statement,
                "evidence_refs": _str_list(item.get("evidence_refs")),
            })
    rationale = data.get("rationale")
    return {
        "action": action,
        "withdrawn_claims": _str_list(data.get("withdrawn_claims")),
        "new_claims": new_claims,
        "rationale": rationale if isinstance(rationale, str) and rationale.strip() else None,
    }


def _validate_chief(data: dict) -> dict:
    resolutions = []
    raw = data.get("resolutions")
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            dispute_id = item.get("dispute_id")
            if not isinstance(dispute_id, str) or not dispute_id.strip():
                continue
            reason = item.get("reason")
            minority = item.get("minority_opinion")
            resolutions.append({
                "dispute_id": dispute_id,
                "resolution": item.get("resolution"),
                "reason": reason if isinstance(reason, str) and reason.strip() else None,
                "evidence_refs": _str_list(item.get("evidence_refs")),
                "minority_opinion": (
                    minority if isinstance(minority, str) and minority.strip() else None
                ),
            })
    return {"resolutions": resolutions}


VALIDATORS = {
    "judge": _validate_judge,
    "challenger": _validate_challenger,
    "correction": _validate_correction,
    "chief": _validate_chief,
}


class HttpJudgeEvaluator:
    """One real evaluator behind every Deep role (judge/challenger/correction/chief).

    The adapter is the judge-only HTTP adapter (R07). Each call is ONE request;
    the answer must be a JSON object for the role — otherwise the role result
    is empty (fail-closed), and the Deep chain marks the stage incomplete.
    """

    supports_challenges = True
    supports_correction = True
    supports_chief = True

    def __init__(self, adapter) -> None:
        self.adapter = adapter

    def __call__(self, *, role: str | None = None, kind: str = "judge", run_dir: Path | None = None,
                 **payload: Any) -> dict:
        validate = VALIDATORS.get(kind)
        if validate is None:
            raise ValueError(f"unknown evaluator kind: {kind!r}")
        prompt = json.dumps(
            {"instruction": JUDGE_SCHEMA_HINT, "kind": kind, "role": role, "input": payload},
            ensure_ascii=False, sort_keys=True,
        )
        envelope = self.adapter.judge(messages=[{"role": "user", "content": prompt}], run_dir=run_dir)
        return validate(_parse_json_object(getattr(envelope, "final_message", "") or ""))


def resolve_judge_evaluator(config: Any, run_dir: Path | None = None) -> tuple[Any, str | None]:
    """Build the production evaluator from ``config.http_api``, or explain why not.

    Returns ``(evaluator, None)`` when the judge HTTP adapter is configured,
    else ``(None, reason)`` — the Deep chain then stays honestly INCOMPLETE
    (scores are never fabricated). Nothing here contacts the network.
    """
    raw = getattr(config, "http_api", None) or {}
    if not raw.get("endpoint_env") or not raw.get("api_key_env"):
        return None, "http_api judge adapter not configured - Deep review incomplete (scores are never fabricated)"
    from ..adapters.http_api import HttpApiAdapter, HttpApiError

    try:
        adapter = HttpApiAdapter(config)
    except HttpApiError as exc:
        return None, f"http_api judge adapter unavailable: {exc}"
    return HttpJudgeEvaluator(adapter), None
