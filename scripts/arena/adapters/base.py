from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config import ArenaConfig

TASK_PROMPT = "Read TASK.md in the current directory and complete it exactly."


def build_workspace_env(config: ArenaConfig, workspace: Path) -> dict[str, str]:
    env = os.environ.copy()
    for name in config.environment_denylist:
        env.pop(name, None)
    # P0-1: http_api credential/endpoint env vars are stripped unconditionally,
    # regardless of environment_policy or the denylist contents.
    http_api = getattr(config, "http_api", None) or {}
    for name in (http_api.get("api_key_env"), http_api.get("endpoint_env")):
        if name:
            env.pop(name, None)
    if config.environment_policy == "strict_allowlist":
        allowed = set(config.environment_allowlist or []) | {"PWD", "PATH"}
        env = {key: value for key, value in env.items() if key in allowed}
    env["PWD"] = str(workspace)
    return env


@dataclass
class Capability:
    name: str
    version: str = "unknown"
    path: str | None = None
    noninteractive: bool = True
    permission: str = "restricted-unattended"
    structured_output: bool = True
    max_turns: bool = False
    budget: bool = False
    timeout: bool = False
    http_api: bool = False
    flags: dict[str, bool] = field(default_factory=dict)


@dataclass
class Envelope:
    status: str
    final_message: str = ""
    reason: str = ""
    usage: dict[str, Any] | None = None
    model: str | None = None
    provider: str | None = None
    effort: str | None = None
    request_id: str | None = None
    session_id: str | None = None
    structured_output: Any = None
    denied_actions: list[Any] = field(default_factory=list)


class BaseAdapter:
    name = "base"
    command = ""

    def probe(self, command: str | None = None) -> Capability:
        path = shutil.which(command or self.command)
        if not path:
            return Capability(name=self.name, path=None, noninteractive=False)
        version = "unknown"
        try:
            proc = subprocess.run(
                [path, "--version"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0:
                version = (proc.stdout or proc.stderr).strip().splitlines()[0]
        except (OSError, subprocess.TimeoutExpired):
            pass
        return Capability(name=self.name, version=version, path=path)

    def build_env(self, workspace: Path, config: ArenaConfig) -> dict[str, str]:
        return build_workspace_env(config, workspace)

    def command_for(self, config: ArenaConfig) -> str:
        agent = config.agents.get(self.name)
        command = agent.command if agent and agent.command else self.command
        if os.name == "nt" and command and not Path(command).suffix:
            # Windows CreateProcess only appends .exe; resolve npm .cmd shims explicitly.
            resolved = shutil.which(command)
            if resolved:
                return resolved
        return command

    def selected_model(self, config: ArenaConfig) -> str | None:
        agent = config.agents.get(self.name)
        if agent and agent.model:
            return agent.model
        if config.model_policy == "override" and config.model_override:
            return config.model_override
        return None

    def selected_effort(self, config: ArenaConfig) -> str | None:
        agent = config.agents.get(self.name)
        return agent.effort if agent else None

    def effort_args(self, config: ArenaConfig, effort: str) -> list[str]:
        # Most CLIs share the same session flag shape; codex overrides this.
        return ["--effort", effort]

    def model_args(self, config: ArenaConfig) -> list[str]:
        model = self.selected_model(config)
        if not model:
            return []
        argv = ["--model", model]
        effort = self.selected_effort(config)
        if effort:
            argv.extend(self.effort_args(config, effort))
        return argv

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        raise NotImplementedError

    def parse_output(self, stdout: str) -> Envelope:
        raise NotImplementedError

    def classify_exit(self, returncode: int, envelope: Envelope) -> tuple[str, str]:
        if envelope.status == "BLOCKED":
            return "BLOCKED", envelope.reason or "blocked"
        if returncode != 0:
            return "FAILED", envelope.reason or f"exit_{returncode}"
        if envelope.status == "SUCCESS":
            return "SUCCESS", envelope.reason
        return "FAILED", envelope.reason or envelope.status.lower()
