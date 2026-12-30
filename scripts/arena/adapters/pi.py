from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..config import ArenaConfig
from .base import BaseAdapter, Envelope, TASK_PROMPT


class PiAdapter(BaseAdapter):
    """Pi headless worker using its documented strict-JSONL event stream."""

    name = "pi"
    command = "pi"

    def probe(self, command=None):
        capability = super().probe(command)
        capability.max_turns = False
        capability.budget = False
        capability.timeout = False
        capability.flags = {
            "json_stream": True,
            "thinking": True,
            "tools": True,
            "no_session": True,
        }
        return capability

    def _entry_argv(self, config: ArenaConfig) -> list[str]:
        agent = config.agents[self.name]
        argv = [self.command_for(config)]
        if agent.cli_entry:
            argv.append(agent.cli_entry)
        if agent.agent_dir:
            argv.extend(["--agent-dir", agent.agent_dir])
        return argv

    def _model_args(self, config: ArenaConfig) -> list[str]:
        model = self.selected_model(config)
        if not model:
            return []
        if model.startswith("magpie/"):
            return ["--provider", "magpie", "--model", model.split("/", 1)[1]]
        return ["--model", model]

    def build_argv(self, workspace: Path, config: ArenaConfig, workspace_type: str) -> list[str]:
        argv = self._entry_argv(config) + [
            "--print",
            "--mode",
            "json",
            "--no-session",
            "--no-extensions",
            "--no-skills",
            "--no-context-files",
            "--no-mcp",
            "--tools",
            "read,bash,edit,write",
        ]
        argv.extend(self._model_args(config))
        effort = self.selected_effort(config)
        if effort:
            argv.extend(["--thinking", effort])
        argv.append(TASK_PROMPT)
        return argv

    def parse_output(self, stdout: str) -> Envelope:
        messages: list[str] = []
        usage: dict[str, Any] | None = None
        model = provider = effort = None
        request_id = session_id = None
        error = ""
        saw_event = False
        for line in stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            saw_event = True
            kind = event.get("type")
            if kind == "session":
                session_id = event.get("id") or session_id
            if kind == "message_end":
                message = event.get("message")
                if not isinstance(message, dict) or message.get("role") != "assistant":
                    continue
                content = message.get("content")
                if isinstance(content, list):
                    text = "\n".join(
                        str(block.get("text") or "")
                        for block in content
                        if isinstance(block, dict) and block.get("type") == "text"
                    ).strip()
                    if text:
                        messages.append(text)
                if isinstance(message.get("usage"), dict):
                    usage = message["usage"]
                model = message.get("model") or model
                provider = message.get("provider") or provider
                effort = message.get("thinkingLevel") or effort
                request_id = message.get("responseId") or message.get("response_id") or request_id
                stop_reason = str(message.get("stopReason") or message.get("stop_reason") or "").lower()
                if stop_reason in {"error", "aborted"}:
                    error = str(message.get("errorMessage") or f"assistant_{stop_reason}")
                elif stop_reason == "length":
                    error = "reasoning_token_cap"
                # CR-026: stop_reason is lowercased above, so "toolUse" never
                # matched; and "length" was unreachable (the branch above
                # already returned). Compare lowercase only.
                elif stop_reason in {"stop", "tooluse", "tool_use"}:
                    error = ""
            elif kind == "auto_retry_end" and event.get("success") is False:
                error = str(event.get("finalError") or "auto_retry_failed")
            elif kind == "error":
                error = str(event.get("error") or event.get("message") or "pi_error")
        if error:
            auth_failure = any(word in error.lower() for word in ("authentication", "unauthorized", "api key", "login"))
            return Envelope(
                status="BLOCKED" if auth_failure else "FAILED",
                final_message=messages[-1] if messages else "",
                reason="authentication_required" if auth_failure else error[:200],
                usage=usage,
                model=model,
                provider=provider,
                effort=effort,
                request_id=request_id,
                session_id=session_id,
            )
        if messages:
            return Envelope(
                status="SUCCESS",
                final_message=messages[-1],
                usage=usage,
                model=model,
                provider=provider,
                effort=effort,
                request_id=request_id,
                session_id=session_id,
            )
        return Envelope(
            status="FAILED",
            reason="no_final_message" if saw_event else "invalid_json",
            usage=usage,
            model=model,
            provider=provider,
            effort=effort,
            request_id=request_id,
            session_id=session_id,
        )
