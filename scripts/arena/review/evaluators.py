"""Phase R R08: the PRODUCTION judge evaluator for the Deep review chain.

Before this module the runner never wired a judge evaluator into
``run_deep_review`` — the HTTP judge adapter (R07) existed and was protocol-
tested, but the production chain always passed ``judge_evaluator=None`` and
Deep was permanently INCOMPLETE. This module closes that call chain:

- ``HttpJudgeEvaluator`` wraps the judge-only HTTP adapter and serves every
  real role through ONE protocol (``kind``): judge, challenger, correction,
  chief. Each call is one budgeted adapter request; the model text must be a
  JSON object usable for the role — anything else raises
  ``EvaluatorOutputError`` (fail-closed: the Deep chain marks the stage
  INCOMPLETE with the real reason; it is NEVER recorded as a legitimate empty
  result such as "no challenge" / "no new evidence" / "no chief").
- Every payload carries an ``evidence_context`` (anonymized claims, frozen
  anchors with bounded excerpts, deterministic checks, rubric hash) so a real
  model can ground its references — never candidate identity.
- ``resolve_judge_evaluator`` builds the evaluator from ``config.http_api``
  (endpoint/credential come from env at request time, never hardcoded). When
  the adapter is not configured — or is misconfigured/egress-unauthorized — it
  returns ``(None, reason)`` so the Deep chain stays honestly INCOMPLETE.

No model id, endpoint or credential is ever written here or logged; the
adapter already strips credentials from the workspace env and records
intent/result around every request. Sending evidence excerpts to an endpoint
is governed by the adapter's egress gate (loopback by default; external
egress requires explicit ``allow_external_egress`` authorization).
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

EXCERPT_CHARS = 400

JUDGE_SCHEMA_HINT = (
    "Return ONLY a JSON object. "
    "judge: {scores:{<metric>:number}, evidence_refs:[anchor_id], rationale:str, veto?:bool} — "
    "score ONLY against the rubric and cite only anchor_ids from evidence_context. "
    "challenger: {challenges:[{dispute_position:str, claim, counter_evidence_refs:[anchor_id], "
    "reason, suggestion, unresolved_reason|null}]} — dispute_position must be one of the listed "
    "positions; challenge only what the cited anchors contradict; return [] when nothing is "
    "contradicted. "
    "correction: {action:'withdraw'|'revise'|'lower_confidence'|'none', withdrawn_claims:[str], "
    "new_claims:[{statement, evidence_refs:[anchor_id]}], rationale} — a new claim must cite an "
    "anchor NOT already cited in evidence_context.first_round_refs; withdrawing an error needs no "
    "new ref. "
    "chief: {resolutions:[{dispute_id, resolution:'accepted'|'rejected'|'amended'|'unresolved', "
    "reason, evidence_refs:[anchor_id], minority_opinion?}]} — decide on verifiable anchors, never "
    "by counting judge votes; cite the anchors that decide each dispute; dispute_id '*' applies "
    "one verdict to every listed dispute."
)


class EvaluatorOutputError(RuntimeError):
    """The model/adapter answer is not usable for the role — never a verdict."""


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
    number = float(value)
    if not math.isfinite(number):
        return None
    return number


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
            position = item.get("dispute_position")
            challenges.append({
                "dispute_position": position if isinstance(position, str) and position.strip() else None,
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

# A usable answer must carry at least this much structure for the role — an
# empty object is NOT a legitimate "nothing to say" (that is {"challenges": []}).
# Presence alone is not enough: the value must have the role's TYPE (and, for
# correction, a known action) — "challenges": null or "action": "bogus" is a
# schema error, never a legitimate empty verdict.
REQUIRED_TYPES = {
    "judge": {"scores": dict},
    "challenger": {"challenges": list},
    "correction": {"action": str},
    "chief": {"resolutions": list},
}
CORRECTION_ACTIONS = {"withdraw", "revise", "lower_confidence", "none"}


def _schema_error(kind: str, data: dict) -> str | None:
    """Why this answer is unusable for the role, or None when it is usable."""
    for key, expected in REQUIRED_TYPES[kind].items():
        if key not in data:
            return f"missing {key!r}"
        if not isinstance(data[key], expected):
            return f"{key!r} must be {expected.__name__}, got {type(data[key]).__name__}"
    if kind == "correction" and data["action"] not in CORRECTION_ACTIONS:
        return f"action {data['action']!r} is not one of {sorted(CORRECTION_ACTIONS)}"
    return None


def _excerpt(anchor: Any) -> str | None:
    """Bounded excerpt from the PRODUCTION anchor schema.

    evidence/anchors.py stores ``excerpt_or_value`` (any JSON value: a string, a
    number, a cell value) next to ``locator_payload``/``locator_type`` — the
    older ``excerpt``/``text`` spellings are accepted for legacy fixtures, but
    the production field is always tried first.
    """
    if not isinstance(anchor, dict):
        return None
    for key in ("excerpt_or_value", "excerpt", "text", "quote", "snippet"):
        value = anchor.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()[:EXCERPT_CHARS]
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            # A numeric cell value is grounding too — but the SAME bound applies
            # (round-4 review: an unbounded 500-digit excerpt leaked through).
            return str(value)[:EXCERPT_CHARS]
    return None


def _locator(anchor: Any) -> Any:
    """The production locator payload, falling back to the legacy key."""
    if not isinstance(anchor, dict):
        return None
    if "locator_payload" in anchor:
        return anchor.get("locator_payload")
    return anchor.get("locator")


def build_evidence_context(run_dir: Path | None, *, first_round_refs: set[str] | None = None,
                           rubric_hash: str | None = None) -> dict:
    """Anonymized grounding for every real role (I5): claims (statements only),
    frozen anchors with bounded excerpts, deterministic checks, the anchors the
    first round already cited, and the rubric hash. Never candidate identity."""
    context: dict = {"claims": [], "anchors": [], "checks": [], "first_round_refs": [], "rubric_hash": rubric_hash}
    if run_dir is None:
        return context
    run_dir = Path(run_dir)
    cited: set[str] = set(first_round_refs or ())
    claims = []
    for result_path in sorted((run_dir / "workers").glob("*/result.json")):
        try:
            payload = json.loads(result_path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        for finding in payload.get("findings") or []:
            if not isinstance(finding, dict):
                continue
            statement = finding.get("statement")
            if isinstance(statement, str) and statement.strip():
                claims.append({
                    "statement": statement,
                    "subject": finding.get("subject"),
                    "period": finding.get("period"),
                    "unit": finding.get("unit"),
                })
            for ref in finding.get("evidence_refs") or []:
                if isinstance(ref, dict) and isinstance(ref.get("anchor_id"), str):
                    cited.add(ref["anchor_id"])
                elif isinstance(ref, str):
                    cited.add(ref)
    context["claims"] = claims
    context["first_round_refs"] = sorted(cited)
    try:
        anchors = json.loads((run_dir / "evidence" / "anchors.json").read_text())
    except (OSError, json.JSONDecodeError):
        anchors = {}
    if isinstance(anchors, dict):
        for anchor_id in sorted(anchors):
            anchor = anchors[anchor_id]
            context["anchors"].append({
                "anchor_id": anchor_id,
                "locator": _locator(anchor),
                "locator_type": anchor.get("locator_type") if isinstance(anchor, dict) else None,
                "file_id": anchor.get("file_id") if isinstance(anchor, dict) else None,
                "excerpt": _excerpt(anchor),
            })
    try:
        summary = json.loads((run_dir / "evidence" / "manifest-summary.json").read_text())
    except (OSError, json.JSONDecodeError):
        summary = {}
    for check in (summary.get("checks") or []) if isinstance(summary, dict) else []:
        if isinstance(check, dict):
            context["checks"].append({
                "check_id": check.get("check_id"),
                "anchor_id": check.get("anchor_id"),
                "layer": check.get("layer"),
                "status": check.get("status"),
            })
    return context


class HttpJudgeEvaluator:
    """One real evaluator behind every Deep role (judge/challenger/correction/chief).

    The adapter is the judge-only HTTP adapter (R07). Each call is ONE request;
    the answer must be a JSON object carrying the role's structure — otherwise
    ``EvaluatorOutputError`` is raised (fail-closed) and the Deep chain marks
    the stage INCOMPLETE with the real reason.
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
        context = build_evidence_context(
            run_dir,
            first_round_refs=payload.pop("_first_round_refs", None),
            rubric_hash=(payload.get("baseline") or {}).get("rubric_hash")
            if isinstance(payload.get("baseline"), dict) else None,
        )
        prompt = json.dumps(
            {"instruction": JUDGE_SCHEMA_HINT, "kind": kind, "role": role,
             "evidence_context": context, "input": payload},
            ensure_ascii=False, sort_keys=True,
        )
        envelope = self.adapter.judge(messages=[{"role": "user", "content": prompt}], run_dir=run_dir)
        status = getattr(envelope, "status", "SUCCESS")
        if status != "SUCCESS":
            raise EvaluatorOutputError(
                f"{kind} adapter returned status {status}: {getattr(envelope, 'reason', None)}"
            )
        data = _parse_json_object(getattr(envelope, "final_message", "") or "")
        problem = _schema_error(kind, data) if data else "not a JSON object"
        if problem is not None:
            # I1/I2: an unusable answer is a FAILED role — never an empty
            # verdict, never "no challenge", never a completed review.
            preview = (getattr(envelope, "final_message", "") or "")[:120].replace(chr(10), " ")
            raise EvaluatorOutputError(f"{kind} output was unusable ({problem}): {preview!r}")
        return validate(data)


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
