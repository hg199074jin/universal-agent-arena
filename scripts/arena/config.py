from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    pass


@dataclass
class AgentConfig:
    command: str | None = None
    enabled: bool = True
    model: str | None = None
    effort: str | None = None
    cli_entry: str | None = None
    agent_dir: str | None = None


@dataclass
class Timeouts:
    setup: int = 300
    agent: int = 900
    verification: int = 300


@dataclass
class ArenaConfig:
    agents: dict[str, AgentConfig] = field(
        default_factory=lambda: {
            "claude": AgentConfig(),
            "codex": AgentConfig(),
            "agy": AgentConfig(),
            "opencode": AgentConfig(),
        }
    )
    max_concurrency: int = 4
    quick_workers: list[str] | None = None
    model_policy: str = "inherit"
    model_override: str | None = None
    permission_profile: str = "restricted-unattended"
    timeouts: Timeouts = field(default_factory=Timeouts)
    max_turns: int | None = None
    max_budget_usd: float | None = None
    input_max_bytes: int = 1024**3
    input_max_files: int = 2000
    environment_policy: str = "inherit_with_denylist"
    environment_denylist: list[str] = field(
        default_factory=lambda: [
            "AWS_SECRET_ACCESS_KEY",
            "AWS_SESSION_TOKEN",
            "GITHUB_TOKEN",
            "GH_TOKEN",
            "NPM_TOKEN",
            "PYPI_TOKEN",
            "DOCKER_PASSWORD",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
        ]
    )
    environment_allowlist: list[str] | None = None
    # Frozen Phase A thresholds (g0-closure.md P1-07). Positive ints; schema
    # versions pinned to 1; never lowered to make negative tests pass.
    event_schema_version: int = 1
    index_schema_version: int = 1
    log_limit_bytes: int = 10 * 1024 * 1024
    result_limit_bytes: int = 8 * 1024 * 1024
    log_tail_bytes: int = 64 * 1024
    heartbeat_interval_seconds: int = 5
    lock_timeout_seconds: int = 10
    telemetry_retention_hours: int = 24
    telemetry_max_bytes: int = 8 * 1024 * 1024
    session_ttl_seconds: int = 3600
    exchange_ttl_seconds: int = 60
    bootstrap_argv: list[str] | None = None
    acceptance_argv: list[str] | None = None
    # BA05: acceptance fixtures injected ONLY into isolated verification copies.
    acceptance_fixture_dir: str | None = None
    workspace_root: str | None = None
    race_type: str = "Mission"
    workspace_type: str = "Document"
    review_depth: str = "Standard"
    delivery_strategy: str | None = None
    # BA03: review strategy (race keeps Gate A semantics; review adds the
    # Rule + Evidence/Domainjudge precondition before verdict freeze, R11a).
    strategy: str = "race"
    review: dict[str, Any] = field(
        default_factory=lambda: {
            "max_judge_requests": 16,
            "max_tool_rounds": 8,
            # Deterministic reference checks are local work, not model tool
            # rounds. Keep a separate generous budget so a realistic snapshot
            # (dozens of claims, hundreds of refs) is fully verified.
            "max_ref_checks": 10000,
        }
    )
    # BB02: Deep budgets (spec-provisional values; PoC-calibrated, frozen before runs).
    deep: dict[str, Any] = field(
        default_factory=lambda: {
            "top_k": 5,
            "planned_logical_calls": 11,
            "hard_cap": 12,
            "wall_clock_seconds": 1800,
            "concurrency": 4,
        }
    )
    export: dict[str, Any] = field(default_factory=lambda: {"max_file_ratio": 3})
    apply: dict[str, Any] = field(default_factory=lambda: {"approval_ttl_hours": 24})
    # Phase C: per-strategy budgets (observed facts vs hard caps; unknown
    # cost is never coerced to 0 — see strategy/budget.py + usage records).
    strategy_budget: dict[str, Any] = field(
        default_factory=lambda: {
            "direct": {"logical_calls": 2, "duration_seconds": 3600},
            "review": {"logical_calls": 16, "duration_seconds": 5400},
            "race": {"logical_calls": 8, "duration_seconds": 3600},
            "debate": {"logical_calls": 12, "duration_seconds": 5400},
            "team": {"logical_calls": 24, "duration_seconds": 7200},
            "hybrid": {"logical_calls": 16, "duration_seconds": 5400},
        }
    )
    # Phase C: capability probing before executing workers.
    capability_probe: bool = True
    # BA03: judge-only HTTP API adapter; endpoint/model/provider from config,
    # credentials ONLY from env (never workspace env, never logs).
    http_api: dict[str, Any] | None = None
    model_expectations: dict[str, dict[str, str]] | None = None
    effort_downgrade: dict[str, Any] = field(
        default_factory=lambda: {
            "mode": "strict",
            "authorized": False,
            "authorization_ref": None,
            "max_auto_downgrades": 0,
            "allowed_reason_codes": [],
        }
    )

    def validate(self) -> None:
        if not self.agents:
            raise ConfigError("at least one agent must be configured")
        if not 1 <= self.max_concurrency <= 4:
            raise ConfigError("max_concurrency must be between 1 and 4")
        if self.model_policy not in {"inherit", "override"}:
            raise ConfigError("model_policy must be inherit or override")
        if self.model_policy == "inherit" and self.model_override is not None:
            raise ConfigError("model_override requires model_policy=override")
        if self.model_policy == "override" and not self.model_override:
            raise ConfigError("model_policy=override requires model_override")
        if self.permission_profile != "restricted-unattended":
            raise ConfigError("only restricted-unattended is supported in V1")
        for name in ("setup", "agent", "verification"):
            value = getattr(self.timeouts, name)
            if not isinstance(value, int) or value <= 0:
                raise ConfigError(f"timeout {name} must be a positive integer")
        if self.max_turns is not None and (not isinstance(self.max_turns, int) or self.max_turns <= 0):
            raise ConfigError("max_turns must be a positive integer or null")
        if self.max_budget_usd is not None and self.max_budget_usd <= 0:
            raise ConfigError("max_budget_usd must be positive or null")
        if self.input_max_bytes <= 0 or self.input_max_files <= 0:
            raise ConfigError("input limits must be positive")
        if self.event_schema_version != 1:
            raise ConfigError("event_schema_version must be 1")
        if self.index_schema_version != 1:
            raise ConfigError("index_schema_version must be 1")
        for name in (
            "log_limit_bytes",
            "result_limit_bytes",
            "log_tail_bytes",
            "heartbeat_interval_seconds",
            "lock_timeout_seconds",
            "telemetry_retention_hours",
            "telemetry_max_bytes",
            "session_ttl_seconds",
            "exchange_ttl_seconds",
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ConfigError(f"{name} must be a positive integer")
        if self.environment_policy not in {"inherit_with_denylist", "strict_allowlist"}:
            raise ConfigError("unsupported environment_policy")
        if self.environment_policy == "strict_allowlist":
            if not self.environment_allowlist:
                raise ConfigError("strict_allowlist requires environment_allowlist")
            if self.environment_denylist:
                raise ConfigError("strict_allowlist conflicts with environment_denylist")
        for name in ("bootstrap_argv", "acceptance_argv"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, list) or not all(isinstance(item, str) for item in value)):
                raise ConfigError(f"{name} must be an array of strings or null")
        if self.acceptance_fixture_dir is not None:
            if not isinstance(self.acceptance_fixture_dir, str) or not self.acceptance_fixture_dir.strip():
                raise ConfigError("acceptance_fixture_dir must be a non-empty path string")
            if not Path(self.acceptance_fixture_dir).is_absolute():
                raise ConfigError("acceptance_fixture_dir must be an absolute path")
        if self.workspace_root is not None:
            if not isinstance(self.workspace_root, str) or not self.workspace_root.strip():
                raise ConfigError("workspace_root must be a non-empty path string")
            if not Path(self.workspace_root).is_absolute():
                raise ConfigError("workspace_root must be an absolute path")
        if self.race_type not in {"Mission", "Track"}:
            raise ConfigError("race_type must be Mission or Track")
        if self.workspace_type not in {"Document", "Build"}:
            raise ConfigError("workspace_type must be Document or Build")
        if self.review_depth not in {"Standard", "Deep"}:
            raise ConfigError("review_depth must be Standard or Deep")
        if self.delivery_strategy not in {None, "winner", "fusion"}:
            raise ConfigError("delivery_strategy must be winner, fusion, or null")
        if self.review_depth == "Deep" and self.strategy not in {"review", "debate"}:
            raise ConfigError(
                "Deep review requires strategy=review or debate; team/hybrid Deep has "
                "no executable review plan (use Standard or an explicit run-level review design)"
            )
        if self.review_depth == "Standard" and self.strategy == "debate":
            raise ConfigError("debate strategy requires review_depth=Deep")
        if not isinstance(self.deep, dict):
            raise ConfigError("deep must be an object")
        for name in ("top_k", "planned_logical_calls", "hard_cap", "wall_clock_seconds", "concurrency"):
            value = self.deep.get(name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ConfigError(f"deep.{name} must be a positive integer")
        if self.deep["hard_cap"] < self.deep["planned_logical_calls"]:
            raise ConfigError("deep.hard_cap must be >= deep.planned_logical_calls")
        if not isinstance(self.export, dict) or not isinstance(self.export.get("max_file_ratio"), (int, float)) or isinstance(self.export["max_file_ratio"], bool) or self.export["max_file_ratio"] <= 0:
            raise ConfigError("export.max_file_ratio must be positive")
        if not isinstance(self.apply, dict) or not isinstance(self.apply.get("approval_ttl_hours"), (int, float)) or isinstance(self.apply["approval_ttl_hours"], bool) or self.apply["approval_ttl_hours"] <= 0:
            raise ConfigError("apply.approval_ttl_hours must be positive")
        if self.strategy not in {"direct", "review", "race", "debate", "team", "hybrid"}:
            raise ConfigError("strategy must be direct, review, race, debate, team or hybrid")
        if not isinstance(self.review, dict):
            raise ConfigError("review must be an object")
        for name in ("max_judge_requests", "max_tool_rounds"):
            value = self.review.get(name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ConfigError(f"review.{name} must be a positive integer")
        # Optional (older frozen configs omit it); generated runs carry the
        # default. When present it must be a positive integer.
        if "max_ref_checks" in self.review:
            value = self.review["max_ref_checks"]
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise ConfigError("review.max_ref_checks must be a positive integer")
        if self.http_api is not None:
            if not isinstance(self.http_api, dict):
                raise ConfigError("http_api must be an object")
            for name in ("endpoint_env", "api_key_env"):
                value = self.http_api.get(name)
                if not isinstance(value, str) or not value.strip():
                    raise ConfigError(f"http_api.{name} must be a non-empty env var name")
            for name in ("model", "provider"):
                value = self.http_api.get(name)
                if value is not None and (not isinstance(value, str) or not value.strip()):
                    raise ConfigError(f"http_api.{name} must be a non-empty string or null")
            timeout = self.http_api.get("timeout_seconds", 120)
            if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
                raise ConfigError("http_api.timeout_seconds must be positive")
            output_bytes = self.http_api.get("max_output_bytes", 1024 * 1024)
            if not isinstance(output_bytes, int) or isinstance(output_bytes, bool) or output_bytes <= 0:
                raise ConfigError("http_api.max_output_bytes must be a positive integer")
            egress = self.http_api.get("allow_external_egress", False)
            if not isinstance(egress, bool):
                raise ConfigError("http_api.allow_external_egress must be a boolean")
        if self.model_expectations is not None:
            from .preflight import EXPECTED_KEYS

            if not isinstance(self.model_expectations, dict):
                raise ConfigError("model_expectations must be an object")
            for agent_id, expectation in self.model_expectations.items():
                if agent_id not in self.agents:
                    raise ConfigError(f"model_expectations references unknown agent: {agent_id}")
                if agent_id not in EXPECTED_KEYS:
                    raise ConfigError(f"model_expectations has no preflight handler for agent: {agent_id}")
                if not isinstance(expectation, dict) or not expectation:
                    raise ConfigError(f"model_expectations for {agent_id} must be a non-empty object")
                unknown = set(expectation) - EXPECTED_KEYS[agent_id]
                if unknown:
                    raise ConfigError(f"unknown model_expectations keys for {agent_id}: {sorted(unknown)}")
                for key, value in expectation.items():
                    if not isinstance(value, str) or not value.strip():
                        raise ConfigError(f"model_expectations.{agent_id}.{key} must be a non-empty string")
        if not isinstance(self.effort_downgrade, dict):
            raise ConfigError("effort_downgrade must be an object")
        if self.effort_downgrade.get("mode") not in {"strict", "business"}:
            raise ConfigError("effort_downgrade.mode must be strict or business")
        if not isinstance(self.effort_downgrade.get("authorized"), bool):
            raise ConfigError("effort_downgrade.authorized must be boolean")
        if self.effort_downgrade.get("mode") == "business" and not self.effort_downgrade.get("authorized"):
            raise ConfigError("business effort downgrade requires explicit authorization")
        if self.effort_downgrade.get("mode") == "business":
            authorization_ref = self.effort_downgrade.get("authorization_ref")
            if not isinstance(authorization_ref, str) or not authorization_ref.strip():
                raise ConfigError("business effort downgrade requires authorization_ref")
        max_downgrades = self.effort_downgrade.get("max_auto_downgrades", 0)
        if not isinstance(max_downgrades, int) or isinstance(max_downgrades, bool) or max_downgrades < 0:
            raise ConfigError("effort_downgrade.max_auto_downgrades must be a non-negative integer")
        if max_downgrades > 1:
            raise ConfigError("effort_downgrade.max_auto_downgrades cannot exceed 1")
        reasons = self.effort_downgrade.get("allowed_reason_codes", [])
        if not isinstance(reasons, list) or not all(isinstance(item, str) for item in reasons):
            raise ConfigError("effort_downgrade.allowed_reason_codes must be an array of strings")
        if self.quick_workers is not None:
            if len(self.quick_workers) != 2 or len(set(self.quick_workers)) != 2:
                raise ConfigError("quick_workers must contain exactly two distinct ids")
            for worker_id in self.quick_workers:
                if worker_id not in self.agents or not self.agents[worker_id].enabled:
                    raise ConfigError(f"quick worker is not enabled: {worker_id}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "agents": {
                name: {
                    "command": agent.command,
                    "enabled": agent.enabled,
                    "model": agent.model,
                    "effort": agent.effort,
                    "cli_entry": agent.cli_entry,
                    "agent_dir": agent.agent_dir,
                }
                for name, agent in self.agents.items()
            },
            "max_concurrency": self.max_concurrency,
            "quick_workers": self.quick_workers,
            "model_policy": self.model_policy,
            "model_override": self.model_override,
            "permission_profile": self.permission_profile,
            "timeouts": {
                "setup": self.timeouts.setup,
                "agent": self.timeouts.agent,
                "verification": self.timeouts.verification,
            },
            "max_turns": self.max_turns,
            "max_budget_usd": self.max_budget_usd,
            "input_max_bytes": self.input_max_bytes,
            "input_max_files": self.input_max_files,
            "environment_policy": self.environment_policy,
            "environment_denylist": self.environment_denylist,
            "environment_allowlist": self.environment_allowlist,
            "event_schema_version": self.event_schema_version,
            "index_schema_version": self.index_schema_version,
            "log_limit_bytes": self.log_limit_bytes,
            "result_limit_bytes": self.result_limit_bytes,
            "log_tail_bytes": self.log_tail_bytes,
            "heartbeat_interval_seconds": self.heartbeat_interval_seconds,
            "lock_timeout_seconds": self.lock_timeout_seconds,
            "telemetry_retention_hours": self.telemetry_retention_hours,
            "telemetry_max_bytes": self.telemetry_max_bytes,
            "session_ttl_seconds": self.session_ttl_seconds,
            "exchange_ttl_seconds": self.exchange_ttl_seconds,
            "bootstrap_argv": self.bootstrap_argv,
            "acceptance_argv": self.acceptance_argv,
            "acceptance_fixture_dir": self.acceptance_fixture_dir,
            "workspace_root": self.workspace_root,
            "race_type": self.race_type,
            "workspace_type": self.workspace_type,
            "review_depth": self.review_depth,
            "delivery_strategy": self.delivery_strategy,
            "strategy": self.strategy,
            "review": self.review,
            "deep": self.deep,
            "export": self.export,
            "apply": self.apply,
            "strategy_budget": self.strategy_budget,
            "capability_probe": self.capability_probe,
            "http_api": self.http_api,
            "model_expectations": self.model_expectations,
            "effort_downgrade": self.effort_downgrade,
        }


def default_config() -> ArenaConfig:
    return ArenaConfig()


@dataclass
class ResolvedConfig:
    config: ArenaConfig
    source: str  # explicit | env | repo_local | default
    path: str | None = None


CONFIG_ENV_VAR = "ARENA_CONFIG"


def resolve_config(
    explicit_path: str | Path | None = None,
    *,
    root: str | Path = ".",
    env: dict[str, str] | None = None,
) -> ResolvedConfig:
    """Precedence (B02): explicit > ARENA_CONFIG > root/config/agents.local.json > defaults.

    An invalid explicit config raises ConfigError; it never falls back silently.
    default_config() itself stays pure and environment-independent.
    """
    if explicit_path:
        return ResolvedConfig(load_config(explicit_path), "explicit", str(explicit_path))
    environment = env if env is not None else os.environ
    env_path = environment.get(CONFIG_ENV_VAR)
    if env_path:
        return ResolvedConfig(load_config(env_path), "env", str(env_path))
    repo_local = Path(root) / "config" / "agents.local.json"
    if repo_local.exists():
        return ResolvedConfig(load_config(repo_local), "repo_local", str(repo_local))
    return ResolvedConfig(default_config(), "default", None)


def _reject_secret_fields(value: Any, path: str = "config") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            lowered = key.lower()
            if lowered in {
                "api_key",
                "apikey",
                "token",
                "access_token",
                "refresh_token",
                "password",
                "secret",
                "authorization",
                "cookie",
            }:
                raise ConfigError(f"secret field is not allowed in repository config: {path}.{key}")
            _reject_secret_fields(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _reject_secret_fields(child, f"{path}[{index}]")


def config_from_dict(data: dict[str, Any]) -> ArenaConfig:
    if not isinstance(data, dict):
        raise ConfigError("config must be a JSON object")
    _reject_secret_fields(data)
    config = default_config()
    allowed = set(config.to_dict())
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"unknown config keys: {sorted(unknown)}")
    for key, value in data.items():
        if key == "agents":
            if not isinstance(value, dict):
                raise ConfigError("agents must be an object")
            agents = {}
            for name, agent_data in value.items():
                if not isinstance(agent_data, dict):
                    raise ConfigError(f"agent {name} must be an object")
                if set(agent_data) - {"command", "enabled", "model", "effort", "cli_entry", "agent_dir"}:
                    raise ConfigError(f"unknown fields for agent {name}")
                for key in ("model", "effort", "cli_entry", "agent_dir"):
                    value = agent_data.get(key)
                    if value is not None and (not isinstance(value, str) or not value.strip()):
                        raise ConfigError(f"agent {name}.{key} must be a non-empty string or null")
                agents[name] = AgentConfig(
                    command=agent_data.get("command"),
                    enabled=agent_data.get("enabled", True),
                    model=agent_data.get("model"),
                    effort=agent_data.get("effort"),
                    cli_entry=agent_data.get("cli_entry"),
                    agent_dir=agent_data.get("agent_dir"),
                )
            config.agents = agents
        elif key == "timeouts":
            if not isinstance(value, dict) or set(value) - {"setup", "agent", "verification"}:
                raise ConfigError("invalid timeouts object")
            config.timeouts = Timeouts(**value)
        else:
            setattr(config, key, copy.deepcopy(value))
    config.validate()
    return config


def load_config(path: str | Path) -> ArenaConfig:
    config_path = Path(path)
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"cannot load config: {exc}") from exc
    return config_from_dict(data)


def select_workers(config: ArenaConfig, quick: bool = False, rotation: int = 0) -> list[str]:
    config.validate()
    enabled = [name for name, agent in config.agents.items() if agent.enabled]
    if not quick:
        return enabled
    if config.quick_workers is not None:
        return list(config.quick_workers)
    if len(enabled) < 2:
        raise ConfigError("Quick mode requires at least two enabled workers")
    start = rotation % len(enabled)
    return [enabled[start], enabled[(start + 1) % len(enabled)]]
