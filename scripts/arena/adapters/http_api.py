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
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import BaseAdapter, Capability, Envelope

DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_OUTPUT_BYTES = 1024 * 1024
PROFILES = {"openai": "openai-compatible", "anthropic": "anthropic-compatible"}
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


class HttpApiError(RuntimeError):
    pass


class ExternalEgressUnauthorized(HttpApiError):
    pass


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow a 3xx: urllib would re-send Authorization to the new host.

    10 §3 requires the resolved scheme/host/path to stay fixed and redirects to
    another host to be refused. Refusing every redirect (even same-host) is the
    conservative reading: the configured endpoint is the only authorized one.
    The raised HTTPError is settled as ``known_failure`` with ``http_3xx``.
    """

    def http_error_302(self, req, fp, code, msg, headers):
        raise urllib.error.HTTPError(
            req.full_url, code, f"redirect refused ({code})", headers, fp
        )

    http_error_301 = http_error_302
    http_error_303 = http_error_302
    http_error_307 = http_error_302
    http_error_308 = http_error_302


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
        is_loopback = parsed.hostname in LOOPBACK_HOSTS
        # CR-007: an external plaintext endpoint is refused EVEN when external
        # egress is authorized — credentials must never cross an unencrypted
        # hop; only loopback may speak plain http.
        if not is_loopback and parsed.scheme != "https":
            raise HttpApiError("external http_api endpoint must use https")
        if not is_loopback and not raw.get("allow_external_egress", False):
            raise ExternalEgressUnauthorized(
                "external endpoint requires allow_external_egress=true and explicit authorization"
            )
        provider = raw.get("provider")
        if provider is None:
            raise HttpApiError(
                "http_api.provider must be set explicitly (openai | anthropic); "
                "an unknown provider is never assumed to speak a verified protocol"
            )
        if provider not in PROFILES:
            raise HttpApiError(
                f"unsupported http_api.provider {provider!r}; supported: {sorted(PROFILES)}"
            )
        return cls(
            endpoint=endpoint.rstrip("/"),
            api_key_env=raw["api_key_env"],
            model=raw.get("model"),
            provider=provider,
            timeout_seconds=float(raw.get("timeout_seconds", DEFAULT_TIMEOUT_SECONDS)),
            max_output_bytes=int(raw.get("max_output_bytes", DEFAULT_MAX_OUTPUT_BYTES)),
            allow_external_egress=bool(raw.get("allow_external_egress", False)),
            profile=PROFILES[provider],
        )

    def request_url(self, path: str) -> str:
        """Join the base endpoint with a protocol path WITHOUT duplicating /v1.

        A configured endpoint of ``https://host/api/v1`` or ``https://host/v1``
        must not become ``.../v1/v1/chat/completions``.
        """
        base = self.endpoint
        if base.endswith("/v1") and path.startswith("/v1/"):
            path = path[3:]
        return base + path

    def credential(self) -> str:
        key = os.environ.get(self.api_key_env, "")
        if not key:
            raise HttpApiError(f"api key env var is not set: {self.api_key_env}")
        return key

    @property
    def is_loopback_endpoint(self) -> bool:
        parsed = urllib.request.urlparse(self.endpoint)
        return parsed.hostname in LOOPBACK_HOSTS


class HttpApiAdapter(BaseAdapter):
    """Judge-only HTTP adapter (no worker argv; used by review judges)."""

    name = "http_api"
    supports_tools = True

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

    # --- protocol body builders (F-R03) -------------------------------------
    def _openai_body(self, messages, tools, responses) -> dict:
        """OpenAI-compatible: real message array (never a re-serialized blob)."""
        body: dict[str, Any] = {"model": self.config.model, "messages": list(messages)}
        if tools:
            body["tools"] = tools
        if responses:
            body["messages"] = list(messages) + list(responses)
        return body

    def _anthropic_body(self, messages, tools, responses) -> dict:
        """Anthropic-compatible: system field + content-block messages."""
        system_parts = [m["content"] for m in messages if m.get("role") == "system"]
        convo = [m for m in messages if m.get("role") != "system"]
        if responses:
            convo = convo + list(responses)
        body: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": int(self.config.max_output_bytes // 4 or 1024),
            "messages": convo,
        }
        if system_parts:
            body["system"] = "\n\n".join(system_parts)
        if tools:
            body["tools"] = tools
        return body

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.config.profile == "anthropic-compatible":
            headers["x-api-key"] = self.config.credential()
            headers["anthropic-version"] = "2023-06-01"
        else:
            headers["Authorization"] = f"Bearer {self.config.credential()}"
        return headers

    def _send(self, body: dict, path: str, timeout: float):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self.config.request_url(path), data=data, headers=self._headers(), method="POST"
        )
        # CR-007: loopback targets and unauthorized-egress configs must NEVER
        # consult ambient proxy env (HTTP_PROXY/HTTPS_PROXY): a proxy would
        # otherwise receive — and can replay or log — judge payloads and the
        # Authorization header. The empty ProxyHandler pins direct connections.
        handlers: list[urllib.request.BaseHandler] = []
        if self.config.is_loopback_endpoint or not self.config.allow_external_egress:
            handlers.append(urllib.request.ProxyHandler({}))
        handlers.append(_RefuseRedirects)
        opener = urllib.request.build_opener(*handlers)
        deadline = time.monotonic() + max(0.0, float(timeout))
        with opener.open(request, timeout=max(0.001, float(timeout))) as response:
            # Read max+1: an over-limit body is REFUSED, never silently
            # truncated. The wall check bounds a slow stream that would
            # otherwise keep resetting its per-chunk socket timeout.
            chunks: list[bytes] = []
            total = 0
            while True:
                if time.monotonic() > deadline:
                    raise HttpApiError("http api response exceeded the remaining wall deadline")
                chunk = response.read(min(65536, self.config.max_output_bytes + 1 - total))
                if not chunk:
                    break
                total += len(chunk)
                if total > self.config.max_output_bytes:
                    raise HttpApiError(
                        f"http api response exceeded max_output_bytes={self.config.max_output_bytes} "
                        "(truncated bodies are refused, not accepted)"
                    )
                chunks.append(chunk)
            return b"".join(chunks), response.headers

    def judge(
        self,
        *,
        messages: list[dict[str, Any]],
        run_dir: Path | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_responses: list[dict[str, Any]] | None = None,
        tool_executor=None,
        max_tool_rounds: int = 0,
        ledger=None,
        run=None,
        charge_budget: bool = True,
        operation_id: str | None = None,
    ) -> Envelope:
        """One logical judge call, possibly with a bounded tool round-loop.

        F-R03: a real EXTERNAL_INTENT is reserved and durably recorded BEFORE
        the first request leaves this process (via runtime.tickets); every
        request — including each tool round — is charged to the shared ledger;
        the outcome is settled exactly once, unknown stays reserved, and no
        path ever re-sends after an unknown result. ``charge_budget=False`` is
        only for an orchestrator that already charged the logical role (Deep):
        the adapter still charges one ``api_requests`` per HTTP request and
        records a durable intent, but omits the duplicate logical charge.

        ``tools``/``tool_executor`` implement the read-only evidence tools; each
        round is a fresh request whose usage is added to the reported total.
        """
        from ..runtime.tickets import (
            remaining_wall_seconds,
            reserve_external_call,
            settle_external_call,
        )

        if self.config.profile == "anthropic-compatible":
            path = "/v1/messages"
            build = self._anthropic_body
        else:
            path = "/chat/completions"
            build = self._openai_body

        # RC02: unknown usage stays null/unknown — never a fabricated zero.
        total_usage: dict[str, Any] = {
            "prompt_tokens": None,
            "completion_tokens": None,
            "rounds": 0,
            "classification": "unknown",
        }
        usage_real_rounds = 0
        usage_known_rounds = 0
        observed_model = None
        last_text = ""
        responses: list[dict[str, Any]] = list(tool_responses or [])
        rounds = 0

        while True:
            body = build(messages, tools, responses)
            ticket = None
            if run is not None and ledger is not None:
                counters = {"api_requests": 1}
                if rounds:
                    # 10 §2: a tool continuation is another API request and a
                    # tool round, but never a second logical role call.
                    counters["tool_rounds"] = 1
                if rounds == 0 and charge_budget:
                    # One logical role call; tool continuations never repeat it
                    # (10 §2: every request reserves API, a role's continuation
                    # does not repeat the logical task).
                    counters["logical_stage_calls"] = 1
                ticket = reserve_external_call(
                    run, ledger, stage="judge", kind="api", request=body,
                    # Deterministic per role+round: a restart of the same stage
                    # finds its own intent and is refused, never re-sent.
                    operation_id=f"{operation_id or 'judge'}:r{rounds}",
                    counters=counters,
                )
                if ticket.is_replay:
                    # RC01: an existing intent is never a licence to send again,
                    # even when no result was recorded (unknown outcome).
                    return Envelope(
                        status="BLOCKED",
                        final_message="",
                        reason=(
                            f"operation {ticket.operation_id} already has a durable intent "
                            f"(settled={ticket.settled}, outcome={ticket.outcome}); no resend"
                        ),
                        usage=total_usage, model=observed_model, provider=self.config.provider,
                    )
            attempt_timeout = float(self.config.timeout_seconds)
            if ticket is not None:
                remaining = remaining_wall_seconds(ticket)
                attempt_timeout = min(attempt_timeout, remaining)
                if attempt_timeout <= 0:
                    settle_external_call(
                        run, ticket, status="known_failure",
                        error_class="deadline_exceeded_before_send",
                    )
                    raise HttpApiError(
                        "frozen run deadline exceeded before the request could be sent"
                    )
            try:
                raw, headers = self._send(body, path, timeout=attempt_timeout)
            except urllib.error.HTTPError as exc:
                if ticket is not None:
                    settle_external_call(run, ticket, status="known_failure",
                                         error_class=f"http_{exc.code}")
                raise HttpApiError(f"http api rejected the request: HTTP {exc.code}") from exc
            except HttpApiError as exc:
                if ticket is not None:
                    # Sent, but the response was unusable/slow: outcome unknown.
                    settle_external_call(run, ticket, status="unknown",
                                         error_class="protocol_after_send")
                raise
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                if ticket is not None:
                    # Ambiguous transport: keep the reservation, never retry.
                    settle_external_call(run, ticket, status="unknown", error_class=type(exc).__name__)
                raise HttpApiError(f"http api request failed (no retry): {exc}") from exc

            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                if ticket is not None:
                    settle_external_call(run, ticket, status="known_failure",
                                         error_class="non_json_body")
                raise HttpApiError("http api returned a non-JSON body") from exc
            if not isinstance(data, dict):
                if ticket is not None:
                    settle_external_call(run, ticket, status="known_failure",
                                         error_class="non_object_body")
                raise HttpApiError("http api returned a non-object JSON body")

            usage = _classify_usage(headers, len(raw), data)
            usage_known_rounds += 1
            if usage.get("classification") == "real":
                usage_real_rounds += 1
            _merge_usage(total_usage, usage)
            total_usage["rounds"] = rounds + 1
            if usage.get("model"):
                observed_model = usage["model"]
            text, calls = _extract_text(data, self.config.profile, with_tool_calls=True)
            if text:
                last_text = text

            if ticket is not None:
                settle_external_call(
                    run, ticket, status="success", usage=usage,
                    observed_model=observed_model, response=data,
                )

            if not calls:
                break
            rounds += 1
            if tool_executor is None or rounds > max_tool_rounds:
                raise HttpApiError(
                    f"model requested tools but no executor/rounds remain "
                    f"(round {rounds} > max_tool_rounds={max_tool_rounds})"
                )
            # The assistant tool_calls/tool_use turn must be echoed back before
            # the tool results; a tool message without it is not a real
            # protocol exchange.
            assistant_turn = _assistant_tool_turn(data, self.config.profile)
            if assistant_turn is not None:
                responses = responses + [assistant_turn]
            responses = tool_executor(calls, responses)

        # Only a fully real accounting may expose token totals; a mixed or
        # estimated round remains unknown rather than pretending partial=total.
        if usage_real_rounds != usage_known_rounds or usage_known_rounds == 0:
            total_usage["prompt_tokens"] = None
            total_usage["completion_tokens"] = None
            total_usage["classification"] = (
                "estimated" if total_usage["classification"] == "estimated" else "unknown"
            )
        else:
            total_usage["classification"] = "real"

        if run_dir is not None:
            _record_intent_result(run_dir, last_text)
        return Envelope(
            status="SUCCESS" if last_text else "BLOCKED",
            final_message=last_text[: self.config.max_output_bytes],
            reason=None if last_text else "empty response",
            usage=total_usage,
            model=observed_model,
            provider=self.config.provider,
        )


def request_sha(payload) -> str:
    from ..runtime.tickets import request_sha256

    return request_sha256(payload)


def _assistant_tool_turn(data: dict[str, Any], profile: str) -> dict[str, Any] | None:
    """The assistant turn that requested tools, ready to echo back verbatim.

    OpenAI expects the assistant message carrying ``tool_calls`` followed by
    one ``role=tool`` message per call. Anthropic expects an assistant content
    block list carrying ``tool_use`` followed by a user turn of
    ``tool_result`` blocks. Without this turn the follow-up request is not a
    valid conversation and real providers reject it.
    """
    if profile == "anthropic-compatible":
        content = data.get("content")
        if isinstance(content, list) and content:
            blocks = [block for block in content if isinstance(block, dict)]
            if any(block.get("type") == "tool_use" for block in blocks):
                return {"role": "assistant", "content": blocks}
        return None
    message = (data.get("choices") or [{}])[0].get("message") or {}
    calls = message.get("tool_calls")
    if not isinstance(calls, list) or not calls:
        return None
    turn: dict[str, Any] = {
        "role": "assistant",
        "content": message.get("content") if isinstance(message.get("content"), str) else "",
        "tool_calls": calls,
    }
    return turn


def _extract_text(data: dict[str, Any], profile: str, *, with_tool_calls: bool = False):
    """Protocol-accurate text + tool-call extraction.

    OpenAI: choices[0].message.{content, tool_calls[]}
    Anthropic: content[] blocks of type text / tool_use

    Returning the tool calls (not just text) is what makes a real tool round
    possible; ``_tool(...)`` in the evaluator turns them into responses.
    """
    text_parts: list[str] = []
    calls: list[dict[str, Any]] = []
    try:
        if profile == "anthropic-compatible":
            for block in data.get("content") or []:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and isinstance(block.get("text"), str):
                    text_parts.append(block["text"])
                elif block.get("type") == "tool_use":
                    calls.append({
                        "id": block.get("id"),
                        "name": block.get("name"),
                        "arguments": block.get("input") or {},
                    })
        else:
            message = (data.get("choices") or [{}])[0].get("message") or {}
            content = message.get("content")
            if isinstance(content, str):
                text_parts.append(content)
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") or {}
                raw_args = function.get("arguments")
                if isinstance(raw_args, str):
                    try:
                        parsed = json.loads(raw_args)
                    except json.JSONDecodeError:
                        parsed = {"_raw": raw_args}
                elif isinstance(raw_args, dict):
                    parsed = raw_args
                else:
                    parsed = {}
                calls.append({
                    "id": call.get("id"),
                    "name": function.get("name"),
                    "arguments": parsed,
                })
    except (AttributeError, IndexError, TypeError):
        pass
    text = "\n".join(part for part in text_parts if part)
    if with_tool_calls:
        return text, calls
    return text


def _merge_usage(total: dict[str, Any], usage: dict[str, Any]) -> None:
    """Accumulate a per-request usage fact without inventing missing values."""
    classification = usage.get("classification", "unknown")
    if classification == "real":
        for key in ("prompt_tokens", "completion_tokens"):
            value = usage.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                total[key] = (total.get(key) or 0) + value
        total["classification"] = "real"
        return
    if classification == "estimated":
        size = usage.get("bytes")
        if isinstance(size, int) and not isinstance(size, bool):
            total["bytes"] = (total.get("bytes") or 0) + size
        if total.get("classification") != "real":
            total["classification"] = "estimated"
        return
    if total.get("classification") != "real":
        total["classification"] = "unknown"


def _classify_usage(headers, bytes_read: int, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Real usage from the RESPONSE BODY first; headers only supplement.

    F-R03: header-only usage was wrong (most real providers report usage in the
    body). ``configured`` model is never reported as ``observed`` — observed
    comes from the response's own model field or is null.
    """
    result: dict[str, Any] = {}
    if isinstance(data, dict):
        usage = data.get("usage")
        if isinstance(usage, dict):
            prompt = usage.get("prompt_tokens")
            if prompt is None:
                prompt = usage.get("input_tokens")
            completion = usage.get("completion_tokens")
            if completion is None:
                completion = usage.get("output_tokens")
            if isinstance(prompt, int) and not isinstance(prompt, bool) and prompt >= 0:
                result["prompt_tokens"] = prompt
            if isinstance(completion, int) and not isinstance(completion, bool) and completion >= 0:
                result["completion_tokens"] = completion
        model = data.get("model")
        if isinstance(model, str) and model.strip():
            result["model"] = model.strip()
    if "prompt_tokens" in result and "completion_tokens" in result:
        result["classification"] = "real"
        return result
    if headers is not None:
        try:
            prompt_tokens = int(headers.get("x-prompt-tokens", -1))
            completion_tokens = int(headers.get("x-completion-tokens", -1))
            if prompt_tokens >= 0 and completion_tokens >= 0:
                result.update({
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "classification": "real",
                })
                return result
        except (TypeError, ValueError):
            pass
    if bytes_read > 0:
        result.update({"bytes": bytes_read, "classification": "estimated"})
        return result
    result["classification"] = "unknown"
    return result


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
