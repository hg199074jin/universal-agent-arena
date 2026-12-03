from __future__ import annotations

import copy
import json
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
        ]
    )
    environment_allowlist: list[str] | None = None
    bootstrap_argv: list[str] | None = None
    acceptance_argv: list[str] | None = None
    workspace_root: str | None = None
    race_type: str = "Mission"
    workspace_type: str = "Document"
    review_depth: str = "Standard"
    model_expectations: dict[str, dict[str, str]] | None = None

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
        if self.review_depth == "Deep":
            raise ConfigError("Deep review is not implemented in V1; use Standard (documented degradation)")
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
            "bootstrap_argv": self.bootstrap_argv,
            "acceptance_argv": self.acceptance_argv,
            "workspace_root": self.workspace_root,
            "race_type": self.race_type,
            "workspace_type": self.workspace_type,
            "review_depth": self.review_depth,
            "model_expectations": self.model_expectations,
        }


def default_config() -> ArenaConfig:
    return ArenaConfig()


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
                if set(agent_data) - {"command", "enabled", "model", "effort"}:
                    raise ConfigError(f"unknown fields for agent {name}")
                for key in ("model", "effort"):
                    value = agent_data.get(key)
                    if value is not None and (not isinstance(value, str) or not value.strip()):
                        raise ConfigError(f"agent {name}.{key} must be a non-empty string or null")
                agents[name] = AgentConfig(
                    command=agent_data.get("command"),
                    enabled=agent_data.get("enabled", True),
                    model=agent_data.get("model"),
                    effort=agent_data.get("effort"),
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
        data = json.loads(config_path.read_text())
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
