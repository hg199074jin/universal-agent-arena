"""Conservative expiry, effort-variant, nested-group, and gateway-key scanner for Magpie (P0-04 / P0-03)."""
from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_PROVIDERS_PATH = Path.home() / ".config" / "magpie" / "providers.json"
DEFAULT_EXPIRY_CUTOFFS: dict[str, str] = {
    # Conservative CST midnight cutoff when vendor specifies calendar date without time
    "tokenrhythm/xing4.1-preview": "2026-12-15T00:00:00+08:00",
    # Vendor API returns 2027-01-07T23:47:43Z == 2027-01-08T07:47:43+08:00
    "qwenwork/deepseek-flash": "2027-01-08T07:47:43+08:00",
}
PROTECTED_AUTO_GROUP_IDS: tuple[str, ...] = (
    "free-first",
    "tad-main",
    "c0-worker",
    "c1-executor",
    "text-free",
    "cascade-c0",
    "cascade-c1",
)
UNAPPROVED_AUTO_PREFIXES: tuple[str, ...] = (
    "stepfun/",
    "stepfun-cn/",
    "yundu/",
    "aihubmix/",
    "grok/",
    "aws-quick/",
)
UNAPPROVED_AUTO_EXACT: tuple[str, ...] = ("zhipu/glm-5.4",)


def parse_iso_dt(value: str | None) -> datetime | None:
    """Parse ISO-8601 date or timestamp; naive values default to Asia/Shanghai (+08:00)."""
    if not value:
        return None
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        s = s + "T00:00:00+08:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone(timedelta(hours=8)))
        return dt
    except ValueError:
        return None


def normalize_cst_iso(value: str | None) -> str | None:
    """Normalize an ISO timestamp to canonical +08:00 ISO-8601 representation."""
    dt = parse_iso_dt(value)
    if dt is None:
        return None
    return dt.astimezone(timezone(timedelta(hours=8))).isoformat()


def strip_variant(model_id: str) -> str:
    """Strip Magpie :effort / #variant suffixes while keeping provider/model intact."""
    base = str(model_id).split("#", 1)[0].strip()
    if ":" in base:
        prefix, suffix = base.rsplit(":", 1)
        if suffix in {"none", "minimal", "low", "medium", "high", "xhigh", "max", "fast"}:
            return prefix
    return base


def extract_variant(model_id: str) -> str | None:
    base = str(model_id).split("#", 1)[0].strip()
    if ":" in base:
        _, suffix = base.rsplit(":", 1)
        if suffix in {"none", "minimal", "low", "medium", "high", "xhigh", "max", "fast"}:
            return suffix
    return None


def load_groups_by_id(
    groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
) -> dict[str, dict[str, Any]]:
    if groups_data is None and providers_path and providers_path.exists():
        try:
            raw = json.loads(providers_path.read_text(encoding="utf-8"))
            groups_data = raw.get("groups") or []
        except (OSError, json.JSONDecodeError):
            groups_data = []
    if isinstance(groups_data, list):
        return {g.get("id"): g for g in groups_data if isinstance(g, dict) and g.get("id")}
    if isinstance(groups_data, dict):
        return dict(groups_data)
    return {}


@dataclass
class ExpandedGroupResult:
    group_or_target: str
    concrete_leaves: list[str] = field(default_factory=list)
    nested_group_refs: list[str] = field(default_factory=list)
    effort_variants: list[str] = field(default_factory=list)
    cycles: list[list[str]] = field(default_factory=list)


def expand_group_refs(
    model_or_group: str,
    groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
    *,
    include_classifier: bool = True,
    _stack: tuple[str, ...] = (),
) -> ExpandedGroupResult:
    """Recursively expand group/<id> including members, rules[].use, review, and classifier."""
    target = str(model_or_group).strip()
    if not target.startswith("group/"):
        eff = [target] if extract_variant(target) else []
        return ExpandedGroupResult(
            group_or_target=target,
            concrete_leaves=[target],
            effort_variants=eff,
        )

    by_id = load_groups_by_id(groups_data, providers_path)
    gid = target[len("group/"):]
    if gid in _stack:
        return ExpandedGroupResult(group_or_target=target, cycles=[list(_stack) + [gid]])
    group_obj = by_id.get(gid)
    if not group_obj:
        return ExpandedGroupResult(group_or_target=target, concrete_leaves=[target])

    next_stack = _stack + (gid,)
    raw_refs: list[str] = []
    for ref in group_obj.get("members") or []:
        if isinstance(ref, str) and ref not in raw_refs:
            raw_refs.append(ref)
    for rule in group_obj.get("rules") or []:
        if isinstance(rule, dict):
            use_ref = rule.get("use")
            if isinstance(use_ref, str) and use_ref and use_ref not in raw_refs:
                raw_refs.append(use_ref)
    for extra_key in ("review", "classifier") if include_classifier else ("review",):
        extra = group_obj.get(extra_key)
        if isinstance(extra, str) and extra and extra not in raw_refs:
            raw_refs.append(extra)

    concrete: list[str] = []
    nested_groups: list[str] = []
    variants: list[str] = []
    cycles: list[list[str]] = []

    for ref in raw_refs:
        if ref.startswith("group/"):
            nested_groups.append(ref)
        sub = expand_group_refs(
            ref,
            by_id,
            None,
            include_classifier=include_classifier,
            _stack=next_stack,
        )
        concrete.extend(sub.concrete_leaves)
        nested_groups.extend(sub.nested_group_refs)
        variants.extend(sub.effort_variants)
        cycles.extend(sub.cycles)

    return ExpandedGroupResult(
        group_or_target=target,
        concrete_leaves=list(dict.fromkeys(concrete)),
        nested_group_refs=list(dict.fromkeys(nested_groups)),
        effort_variants=list(dict.fromkeys(variants)),
        cycles=cycles,
    )


@dataclass
class ExpiryFinding:
    surface: str  # "group" | "nested_group" | "gateway_key" | "executor"
    owner_id: str  # e.g. "c0-worker", "free-first", "gw-key-id"
    member_ref: str  # exact raw entry including :effort or group/
    base_model: str
    severity: str  # "BLOCK" | "WARN"
    finding_type: str  # "EXPIRED" | "EXPIRING_WITHIN_WINDOW" | "GATEWAY_GROUP_BYPASS" | "WILDCARD_ALLOW" | "UNAPPROVED_LEAK"
    expires_at: str | None = None
    hours_remaining: float | None = None
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_member_expiry(
    member_ref: str,
    *,
    expiry_cutoffs: dict[str, str] | None = None,
    now: datetime | None = None,
    warn_within_hours: float = 96.0,
) -> tuple[str | None, float | None, str | None]:
    """Return (status, hours_remaining, normalized_cutoff_iso) if member has an expiry cutoff."""
    cutoffs = expiry_cutoffs if expiry_cutoffs is not None else DEFAULT_EXPIRY_CUTOFFS
    base = strip_variant(member_ref)
    raw_cutoff = cutoffs.get(base)
    if not raw_cutoff:
        return None, None, None
    cutoff_dt = parse_iso_dt(raw_cutoff)
    if cutoff_dt is None:
        return "EXPIRED", 0.0, raw_cutoff
    current_dt = now or datetime.now(timezone(timedelta(hours=8)))
    if current_dt.tzinfo is None:
        current_dt = current_dt.replace(tzinfo=timezone(timedelta(hours=8)))
    delta_h = (cutoff_dt - current_dt).total_seconds() / 3600.0
    norm = cutoff_dt.astimezone(timezone(timedelta(hours=8))).isoformat()
    if current_dt >= cutoff_dt:
        return "EXPIRED", round(delta_h, 2), norm
    if delta_h <= warn_within_hours:
        return "EXPIRING_WITHIN_WINDOW", round(delta_h, 2), norm
    return "ACTIVE_TIMED", round(delta_h, 2), norm


def scan_groups_for_expiry_and_leaks(
    *,
    providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
    groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    expiry_cutoffs: dict[str, str] | None = None,
    now: datetime | None = None,
    warn_within_hours: float = 96.0,
    protected_auto_groups: tuple[str, ...] = PROTECTED_AUTO_GROUP_IDS,
) -> list[ExpiryFinding]:
    """Scan all Magpie groups (including nested refs & :effort variants) for expiry and auto-path leaks."""
    by_id = load_groups_by_id(groups_data, providers_path)
    findings: list[ExpiryFinding] = []
    for gid, group_obj in by_id.items():
        direct_members = set(group_obj.get("members") or [])
        expanded = expand_group_refs(f"group/{gid}", by_id, None, include_classifier=True)
        for cyc in expanded.cycles:
            findings.append(
                ExpiryFinding(
                    surface="group",
                    owner_id=gid,
                    member_ref="->".join(cyc),
                    base_model="",
                    severity="BLOCK",
                    finding_type="GROUP_CYCLE",
                    detail=f"Cycle detected in group {gid}",
                )
            )
        for leaf in expanded.concrete_leaves:
            base = strip_variant(leaf)
            surface = "group" if leaf in direct_members else "nested_group"
            status, hrs, cutoff_iso = check_member_expiry(
                leaf,
                expiry_cutoffs=expiry_cutoffs,
                now=now,
                warn_within_hours=warn_within_hours,
            )
            if status in ("EXPIRED", "EXPIRING_WITHIN_WINDOW"):
                findings.append(
                    ExpiryFinding(
                        surface=surface,
                        owner_id=gid,
                        member_ref=leaf,
                        base_model=base,
                        severity="BLOCK" if status == "EXPIRED" else "WARN",
                        finding_type=status,
                        expires_at=cutoff_iso,
                        hours_remaining=hrs,
                        detail=f"{'Expired' if status == 'EXPIRED' else 'Within conservative cutoff window'} via {surface} {gid}",
                    )
                )
            if gid in protected_auto_groups:
                if any(base.startswith(p) for p in UNAPPROVED_AUTO_PREFIXES) or base in UNAPPROVED_AUTO_EXACT:
                    findings.append(
                        ExpiryFinding(
                            surface=surface,
                            owner_id=gid,
                            member_ref=leaf,
                            base_model=base,
                            severity="BLOCK",
                            finding_type="UNAPPROVED_LEAK",
                            detail=f"Unapproved model {leaf} reachable from auto group {gid}",
                        )
                    )
    return findings


def scan_gateway_key_allowlist(
    key_id: str,
    models_list: list[str],
    *,
    groups_data: list[dict[str, Any]] | dict[str, dict[str, Any]] | None = None,
    providers_path: Path | None = DEFAULT_PROVIDERS_PATH,
    expiry_cutoffs: dict[str, str] | None = None,
    now: datetime | None = None,
    warn_within_hours: float = 96.0,
) -> list[ExpiryFinding]:
    """Scan a Magpie gateway key allowlist for group/* bypasses, wildcards, and expiring/unapproved models."""
    by_id = load_groups_by_id(groups_data, providers_path)
    findings: list[ExpiryFinding] = []
    for entry in models_list:
        raw = str(entry).strip()
        if not raw:
            continue
        if raw == "all" or "*" in raw:
            findings.append(
                ExpiryFinding(
                    surface="gateway_key",
                    owner_id=key_id,
                    member_ref=raw,
                    base_model=raw,
                    severity="BLOCK",
                    finding_type="WILDCARD_ALLOW",
                    detail="Wildcard model rule allows unapproved or nested bypass models",
                )
            )
            continue
        if raw.startswith("group/"):
            expanded = expand_group_refs(raw, by_id, None, include_classifier=True)
            findings.append(
                ExpiryFinding(
                    surface="gateway_key",
                    owner_id=key_id,
                    member_ref=raw,
                    base_model=raw,
                    severity="BLOCK",
                    finding_type="GATEWAY_GROUP_BYPASS",
                    detail=(
                        f"Gateway key allowlist contains {raw}; Magpie validates outer group name only "
                        f"and bypasses inner allowlists ({len(expanded.concrete_leaves)} concrete leaves)"
                    ),
                )
            )
            for leaf in expanded.concrete_leaves:
                status, hrs, cutoff_iso = check_member_expiry(
                    leaf, expiry_cutoffs=expiry_cutoffs, now=now, warn_within_hours=warn_within_hours
                )
                if status in ("EXPIRED", "EXPIRING_WITHIN_WINDOW"):
                    findings.append(
                        ExpiryFinding(
                            surface="gateway_key",
                            owner_id=key_id,
                            member_ref=f"{raw}->{leaf}",
                            base_model=strip_variant(leaf),
                            severity="BLOCK" if status == "EXPIRED" else "WARN",
                            finding_type=status,
                            expires_at=cutoff_iso,
                            hours_remaining=hrs,
                            detail=f"Expiring leaf reachable via {raw}",
                        )
                    )
            continue

        base = strip_variant(raw)
        if any(base.startswith(p) for p in UNAPPROVED_AUTO_PREFIXES) or base in UNAPPROVED_AUTO_EXACT:
            findings.append(
                ExpiryFinding(
                    surface="gateway_key",
                    owner_id=key_id,
                    member_ref=raw,
                    base_model=base,
                    severity="BLOCK",
                    finding_type="UNAPPROVED_LEAK",
                    detail=f"Unapproved model {raw} directly present in gateway key allowlist",
                )
            )
        status, hrs, cutoff_iso = check_member_expiry(
            raw, expiry_cutoffs=expiry_cutoffs, now=now, warn_within_hours=warn_within_hours
        )
        if status in ("EXPIRED", "EXPIRING_WITHIN_WINDOW"):
            findings.append(
                ExpiryFinding(
                    surface="gateway_key",
                    owner_id=key_id,
                    member_ref=raw,
                    base_model=base,
                    severity="BLOCK" if status == "EXPIRED" else "WARN",
                    finding_type=status,
                    expires_at=cutoff_iso,
                    hours_remaining=hrs,
                    detail=f"Direct expiry finding on gateway key {key_id}",
                )
            )
    return findings


def parse_magpie_gateway_models_output(raw_text: str) -> list[str]:
    """Parse `magpie gateway-key models <id>` output line like `cascade-r2-test: only a, b, c`."""
    text = raw_text.strip()
    if ":" not in text:
        return []
    rhs = text.split(":", 1)[1].strip()
    if rhs.startswith("only "):
        rhs = rhs[len("only "):].strip()
        return [item.strip() for item in rhs.split(",") if item.strip()]
    if rhs in ("every model", "all"):
        return ["all"]
    if rhs in ("none", "no models"):
        return []
    return [item.strip() for item in rhs.split(",") if item.strip()]


def fetch_gateway_key_models_via_cli(key_id: str) -> list[str]:
    proc = subprocess.run(
        ["magpie", "gateway-key", "models", key_id],
        capture_output=True,
        text=True,
        timeout=15.0,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        raise RuntimeError(f"magpie gateway-key models failed ({proc.returncode}): {proc.stderr.strip()}")
    return parse_magpie_gateway_models_output(proc.stdout)
