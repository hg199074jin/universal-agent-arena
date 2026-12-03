"""HTTP API adapter (BA03): judge-only, env-only credentials, no silent retries.

Endpoint/model/provider all come from ``config.http_api`` — never hardcoded.
Credentials are read from the named env var at request time and never enter
workspace env (adapters.base strips them unconditionally), logs, or events.
Every request is wrapped in EXTERNAL_INTENT/EXTERNAL_RESULT with no automatic
retry; capability probe failures degrade explicitly (rule+human/legacy), usage
is classified real / estimated / unknown.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import BaseAdapter, Capability, Envelope

DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_OUTPUT_BYTES = 1024 * 1024
PROFILES = {"openai": "openai-compatible", "anthropic": "anthropic-compatible"}


class HttpApiError(RuntimeError):
    pass


class ExternalEgressUnauthorized(HttpApiError):
    pass


@dataclass
class HttpApiConfig:
    endpoint: str
    api_key_env: str
    model: str | None
    provider: str | None
    timeout_seconds: float
    max_output_bytes: int
    allow_external_egress: bool
    profile: str

    @classmethod
    def from_config(cls, arena_config) -> "HttpApiConfig":
        raw = arena_config.http_api or {}
        endpoint = os.environ.get(raw["endpoint_env"], "")
        if not endpoint:
            raise HttpApiError(f"endpoint env var is not set: {raw['endpoint_env']}")
        if "://" not in endpoint:
            raise HttpApiError("http_api endpoint must be an absolute URL")
        parsed = urllib.request.urlparse(endpoint)
        if parsed.username or parsed.password:
            raise HttpApiError("http_api endpoint must not carry userinfo")
        if parsed.scheme not in {"http", "https"}:
            raise HttpApiError("http_api endpoint must be http(s)")
        is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        if not is_loopback and not raw.get("allow_external_egress", False):
            raise ExternalEgressUnauthorized(
                "external endpoint requires allow_external_egress=true and explicit authorization"
            )
        provider = raw.get("provider") or "openai"
        return cls(
            endpoint=endpoint,
            api_key_env=raw["api_key_env"],
            model=raw.get("model"),
            provider=provider,
            timeout_seconds=float(raw.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)),
            max_output_bytes=int(raw.get("max_output_bytes", DEFAULT_MAX_OUTPUT_BYTES)),
            allow_external_egress=bool(raw.get("allow_external_egress", False)),
            profile=PROFILES.get(provider, "openai-compatible"),
        )

    def credential(self) -> str:
        key = os.environ.get(self.api_key_env, "")
        if not key:
            raise HttpApiError(f"api key env var is not set: {self.api_key_env}")
        return key


class HttpApiAdapter(BaseAdapter):
    """Judge-only HTTP adapter (no worker argv; used by review judges)."""

    name = "http_api"

    def __init__(self, config) -> None:
        self.config = HttpApiConfig.from_config(config)

    def probe(self, command: str | None = None) -> Capability:
        return Capability(
            name="http_api",
            version="1.0",
            path=None,
            noninteractive=True,
            structured_output=True,
            flags={"http_api": True},
        )

    def build_argv(self, workspace: Path, config, workspace_type: str) -> list[str]:
        raise HttpApiError("http_api adapter is judge-only; it never builds worker argv")

    def judge(self, *, messages: list[dict[str, Any]], run_dir: Path | None = None) -> Envelope:
        """One budgeted request; never retries; records intent/result via runner lifecycle."""
        payload: dict[str, Any]
        if self.config.profile == "anthropic-compatible":
            payload = {"model": self.config.model, "messages": messages, "max_tokens": 4096}
            path = "/v1/messages"
        else:
            payload = {
                "model": self.config.model,
                "messages": [{"role": "user", "content": json.dumps(messages)}],
            }
            path = "/chat/completions"
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            self.config.endpoint.rstrip("/") + path,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.credential()}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:
                raw = response.read(self.config.max_output_bytes)
                usage = _classify_usage(response.headers, len(raw))
        except urllib.error.HTTPError as exc:
            raise HttpApiError(f"http api rejected the request: HTTP {exc.code}") from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise HttpApiError(f"http api request failed (no retry): {exc}") from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise HttpApiError("http api returned a non-JSON body") from exc
        text = _extract_text(data, self.config.profile)
        if run_dir is not None:
            _record_intent_result(run_dir, text)
        return Envelope(
            status="SUCCESS" if text else "BLOCKED",
            final_message=text[: self.config.max_output_bytes],
            reason=None if text else "empty response",
            usage=usage,
            model=self.config.model,
            provider=self.config.provider,
        )


def _extract_text(data: dict[str, Any], profile: str) -> str:
    try:
        if profile == "anthropic-compatible":
            return str(data["content"][0]["text"])
        choices = data["choices"]
        return str(choices[0]["message"]["content"])
    except (KeyError, IndexError, TypeError):
        return ""


def _classify_usage(headers, bytes_read: int) -> dict[str, Any]:
    if headers is not None:
        try:
            prompt_tokens = int(headers.get("x-prompt-tokens", -1))
            completion_tokens = int(headers.get("x-completion-tokens", -1))
            if prompt_tokens >= 0 and completion_tokens >= 0:
                return {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "classification": "real"}
        except (TypeError, ValueError):
            pass
    if bytes_read > 0:
        return {"bytes": bytes_read, "classification": "estimated"}
    return {"classification": "unknown"}


def _record_intent_result(run_dir: Path, observed: str) -> None:
    """Best-effort audit trail; the runner lifecycle owns durable events."""
    audit = Path(run_dir) / "judge" / "http-audit.jsonl"
    audit.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    entry = {"observed_at_utc": _utc_now(), "bytes": len(observed), "usage_classification": "recorded"}
    with audit.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
