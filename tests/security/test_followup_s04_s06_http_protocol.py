"""Phase R follow-up / S04-S06 / F-R03: the HTTP judge adapter speaks REAL protocols.

RED (b78a032): OpenAI path re-wrapped the message list into a single user string,
Anthropic used a Bearer token instead of x-api-key/anthropic-version, usage came
only from headers, the configured model was reported as observed, there was no
tool loop, a truncated body was accepted, and the audit record was written after
the request instead of a durable intent before it.

These tests run a REAL loopback HTTP server, capture the exact bytes the adapter
sends, and assert on the wire format — not on a mocked Envelope.
"""
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from arena.adapters.http_api import HttpApiAdapter, HttpApiError
from arena.config import config_from_dict, default_config
from arena.manifest import create_run
from arena.review.budget import BudgetLedger
from arena.runtime.events import replay
from arena.runtime import lifecycle

ENDPOINT_ENV = "ARENA_S04_ENDPOINT"
KEY_ENV = "ARENA_S04_KEY"


class _Capture:
    def __init__(self):
        self.requests: list[dict] = []
        self.lock = threading.Lock()


def _server(capture: _Capture, responses: list[dict], *, status: int = 200, raw: bytes | None = None):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            with capture.lock:
                capture.requests.append({
                    "path": self.path,
                    "headers": dict(self.headers),
                    "body": body,
                    "auth_present": "Authorization" in self.headers,
                    "x_api_key_present": "x-api-key" in self.headers,
                    "anthropic_version": self.headers.get("anthropic-version"),
                })
                index = len(capture.requests) - 1
            if raw is not None:
                payload = raw
            elif responses:
                payload = json.dumps(responses[min(index, len(responses) - 1)]).encode("utf-8")
            else:
                payload = b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


class HttpProtocolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        os.environ[KEY_ENV] = "s04-test-key"
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.run.run_dir.mkdir(parents=True, exist_ok=True)
        self.ledger = BudgetLedger(planned_logical_calls=8, hard_cap=12,
                                   ledger_path=self.run.run_dir / "budget-ledger.json")

    def tearDown(self):
        os.environ.pop(ENDPOINT_ENV, None)
        os.environ.pop(KEY_ENV, None)
        self.tmp.cleanup()

    def _config(self, provider="openai", endpoint="http://127.0.0.1:1/v1", **extra):
        base = default_config()
        base.http_api = {
            "endpoint_env": ENDPOINT_ENV, "api_key_env": KEY_ENV,
            "provider": provider, "model": "configured-model",
            "timeout_seconds": 10, "max_output_bytes": extra.pop("max_output_bytes", 8192),
        }
        base.http_api.update(extra)
        return base

    def _serve(self, responses, **kw):
        capture = _Capture()
        server, thread = _server(capture, responses, **kw)
        os.environ[ENDPOINT_ENV] = f"http://127.0.0.1:{server.server_port}/v1"
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        return capture

    # --- S04: real protocol bodies -----------------------------------------
    def test_openai_body_is_a_real_message_array_not_a_reserialized_blob(self):
        capture = self._serve([{
            "model": "observed-model-7",
            "choices": [{"message": {"content": '{"scores": {"accuracy": 5}}'}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 7},
        }])
        adapter = HttpApiAdapter(self._config("openai"))
        envelope = adapter.judge(
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "u"}],
            run_dir=self.run.run_dir,
        )
        sent = capture.requests[0]
        self.assertEqual(sent["path"], "/v1/chat/completions")
        self.assertIsInstance(sent["body"]["messages"], list)
        self.assertEqual([m["role"] for m in sent["body"]["messages"]], ["system", "user"])
        self.assertEqual(sent["body"]["messages"][1]["content"], "u",
                         "each message keeps its own content (not a nested JSON blob)")
        # usage comes from the BODY, and observed model from the response
        self.assertEqual(envelope.usage["prompt_tokens"], 11)
        self.assertEqual(envelope.usage["completion_tokens"], 7)
        self.assertEqual(envelope.usage["classification"], "real")
        self.assertEqual(envelope.model, "observed-model-7")
        self.assertNotEqual(envelope.model, "configured-model")

    def test_anthropic_uses_x_api_key_and_anthropic_version(self):
        capture = self._serve([{
            "model": "claude-observed",
            "content": [{"type": "text", "text": '{"scores": {"accuracy": 6}}'}],
            "usage": {"input_tokens": 20, "output_tokens": 9},
        }])
        adapter = HttpApiAdapter(self._config("anthropic"))
        envelope = adapter.judge(
            messages=[{"role": "system", "content": "sys"}, {"role": "user", "content": "u"}],
            run_dir=self.run.run_dir,
        )
        sent = capture.requests[0]
        self.assertEqual(sent["path"], "/v1/messages")
        self.assertTrue(sent["x_api_key_present"], "anthropic must use x-api-key")
        self.assertFalse(sent["auth_present"], "anthropic must NOT use a Bearer header")
        self.assertEqual(sent["anthropic_version"], "2023-06-01")
        self.assertEqual(sent["body"]["system"], "sys")
        self.assertEqual(envelope.usage["prompt_tokens"], 20)
        self.assertEqual(envelope.usage["completion_tokens"], 9)

    def test_endpoint_v1_is_not_duplicated(self):
        capture = self._serve([{"choices": [{"message": {"content": "ok"}}]}])
        adapter = HttpApiAdapter(self._config("openai"))
        adapter.judge(messages=[{"role": "user", "content": "u"}])
        self.assertEqual(capture.requests[0]["path"], "/v1/chat/completions")

    # --- S05: tool loop ----------------------------------------------------
    def test_tool_round_is_a_second_real_request_with_results(self):
        capture = self._serve([
            {"choices": [{"message": {"content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "get_anchor", "arguments": json.dumps({"anchor_id": "A1"})},
            }]}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}},
            {"choices": [{"message": {"content": '{"scores": {"accuracy": 8}}'}}],
             "usage": {"prompt_tokens": 7, "completion_tokens": 3}},
        ])

        def executor(calls, prior):
            self.assertEqual(calls[0]["name"], "get_anchor")
            self.assertEqual(calls[0]["arguments"], {"anchor_id": "A1"})
            return prior + [{
                "role": "tool", "tool_call_id": "call_1",
                "content": json.dumps({"anchor_id": "A1", "excerpt": "165.00"}),
            }]

        adapter = HttpApiAdapter(self._config("openai"))
        envelope = adapter.judge(
            messages=[{"role": "user", "content": "u"}], tools=[{"type": "function"}],
            tool_executor=executor, max_tool_rounds=2, run_dir=self.run.run_dir,
        )
        self.assertEqual(len(capture.requests), 2, "the tool round must be a real second request")
        second_messages = capture.requests[1]["body"]["messages"]
        self.assertEqual(second_messages[-2]["role"], "assistant",
                         "the assistant tool_calls turn must be echoed back")
        self.assertEqual(second_messages[-2]["tool_calls"][0]["id"], "call_1")
        self.assertEqual(second_messages[-1]["role"], "tool")
        self.assertEqual(envelope.usage["rounds"], 2)
        self.assertEqual(envelope.usage["prompt_tokens"], 12, "usage accumulates over rounds")
        self.assertIn("accuracy", envelope.final_message)

    def test_tool_round_charges_api_requests_but_not_logical_twice(self):
        """10 §2: every request reserves API; a role's continuation does not
        repeat the logical task. A tool round must therefore add api_requests
        without adding a second logical_stage_calls."""
        self._serve([
            {"choices": [{"message": {"content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": "get_anchor", "arguments": json.dumps({"anchor_id": "A1"})},
            }]}}]},
            {"choices": [{"message": {"content": '{"scores": {"accuracy": 8}}'}}]},
        ])

        def executor(calls, prior):
            return prior + [{
                "role": "tool", "tool_call_id": "call_1",
                "content": json.dumps({"anchor_id": "A1"}),
            }]

        adapter = HttpApiAdapter(self._config("openai"))
        adapter.judge(
            messages=[{"role": "user", "content": "u"}], tools=[{"type": "function"}],
            tool_executor=executor, max_tool_rounds=2, run_dir=self.run.run_dir,
            ledger=self.ledger, run=self.run,
        )
        self.assertEqual(self.ledger.metrics["api_requests"], 2)
        self.assertEqual(self.ledger.metrics["logical_stage_calls"], 1)
        self.assertEqual(self.ledger.metrics["tool_rounds"], 1)

    def test_anthropic_tool_round_uses_tool_use_and_tool_result_blocks(self):
        capture = self._serve([{
            "model": "claude-observed",
            "content": [{
                "type": "tool_use", "id": "toolu_1", "name": "get_anchor",
                "input": {"run_id": self.run.manifest["run_id"], "anchor_id": "A1"},
            }],
        }, {
            "model": "claude-observed",
            "content": [{"type": "text", "text": '{"scores": {"accuracy": 7}}'}],
        }])

        def executor(calls, prior):
            self.assertEqual(calls[0]["name"], "get_anchor")
            return prior + [{
                "role": "user",
                "content": [{
                    "type": "tool_result", "tool_use_id": "toolu_1",
                    "content": json.dumps({"anchor_id": "A1"}),
                }],
            }]

        adapter = HttpApiAdapter(self._config("anthropic"))
        adapter.judge(
            messages=[{"role": "user", "content": "u"}], tools=[{"name": "get_anchor"}],
            tool_executor=executor, max_tool_rounds=2, run_dir=self.run.run_dir,
        )
        follow_up = capture.requests[1]["body"]
        self.assertEqual(follow_up["messages"][-2]["role"], "assistant")
        self.assertEqual(follow_up["messages"][-2]["content"][0]["type"], "tool_use")
        self.assertEqual(follow_up["messages"][-1]["role"], "user")
        self.assertEqual(follow_up["messages"][-1]["content"][0]["type"], "tool_result")
        self.assertEqual(follow_up["messages"][-1]["content"][0]["tool_use_id"], "toolu_1")

    def test_tool_call_without_executor_is_refused(self):
        self._serve([{"choices": [{"message": {"content": "", "tool_calls": [{
            "id": "c", "function": {"name": "read_range", "arguments": "{}"},
        }]}}]}])
        adapter = HttpApiAdapter(self._config("openai"))
        with self.assertRaises(HttpApiError):
            adapter.judge(messages=[{"role": "user", "content": "u"}], max_tool_rounds=0)

    # --- S06: failure classes ---------------------------------------------
    def test_truncated_body_is_refused_not_accepted(self):
        capture = _Capture()
        big = json.dumps({"choices": [{"message": {"content": "x" * 500}}]}).encode()
        server, thread = _server(capture, [], raw=big)
        os.environ[ENDPOINT_ENV] = f"http://127.0.0.1:{server.server_port}/v1"
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        adapter = HttpApiAdapter(self._config("openai", max_output_bytes=64))
        with self.assertRaises(HttpApiError) as ctx:
            adapter.judge(messages=[{"role": "user", "content": "u"}])
        self.assertIn("exceeded max_output_bytes", str(ctx.exception))

    def test_http_429_is_a_known_failure_and_is_not_retried(self):
        capture = _Capture()
        server, thread = _server(capture, [], status=429)
        os.environ[ENDPOINT_ENV] = f"http://127.0.0.1:{server.server_port}/v1"
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        adapter = HttpApiAdapter(self._config("openai"))
        with self.assertRaises(HttpApiError):
            adapter.judge(messages=[{"role": "user", "content": "u"}],
                          run=self.run, ledger=self.ledger)
        self.assertEqual(len(capture.requests), 1, "no automatic retry")
        results = [r.event["payload"] for r in replay(lifecycle.run_stream(self.run))
                   if r.event["kind"] == "EXTERNAL_RESULT"]
        self.assertTrue(results, "no EXTERNAL_RESULT was recorded")
        self.assertEqual(results[-1]["status"], "known_failure")
        self.assertEqual(results[-1]["error_class"], "http_429")

    def test_redirect_is_refused_and_credentials_are_not_forwarded(self):
        """10 §3: the resolved scheme/host/path is fixed; a 3xx must never
        re-send Authorization to another host (urllib's default does)."""
        target_seen: list[dict] = []

        class Target(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                target_seen.append(dict(self.headers))
                payload = b'{"choices": [{"message": {"content": "should-not-arrive"}}]}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        target = ThreadingHTTPServer(("127.0.0.1", 0), Target)
        target_thread = threading.Thread(target=target.serve_forever, daemon=True)
        target_thread.start()
        self.addCleanup(lambda: (target.shutdown(), target.server_close(), target_thread.join(timeout=5)))

        class Redirect(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                self.send_response(302)
                self.send_header(
                    "Location",
                    f"http://127.0.0.1:{target.server_port}/v1/chat/completions",
                )
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        redirect = ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        redirect_thread = threading.Thread(target=redirect.serve_forever, daemon=True)
        redirect_thread.start()
        self.addCleanup(
            lambda: (redirect.shutdown(), redirect.server_close(), redirect_thread.join(timeout=5))
        )
        os.environ[ENDPOINT_ENV] = f"http://127.0.0.1:{redirect.server_port}/v1"
        adapter = HttpApiAdapter(self._config("openai"))
        with self.assertRaises(HttpApiError):
            adapter.judge(messages=[{"role": "user", "content": "u"}],
                          run=self.run, ledger=self.ledger)
        self.assertEqual(target_seen, [], "the redirect target must never receive the request")
        results = [r.event["payload"] for r in replay(lifecycle.run_stream(self.run))
                   if r.event["kind"] == "EXTERNAL_RESULT"]
        self.assertTrue(results)
        self.assertEqual(results[-1]["status"], "known_failure")
        self.assertEqual(results[-1]["error_class"], "http_302")

    def test_non_json_body_is_refused(self):
        capture = _Capture()
        server, thread = _server(capture, [], raw=b"<html>not json</html>")
        os.environ[ENDPOINT_ENV] = f"http://127.0.0.1:{server.server_port}/v1"
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        adapter = HttpApiAdapter(self._config("openai"))
        with self.assertRaises(HttpApiError):
            adapter.judge(messages=[{"role": "user", "content": "u"}])

    def test_intent_is_durable_before_the_server_sees_the_request(self):
        capture = _Capture()
        seen_intents: list[int] = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                events = list(replay(lifecycle.run_stream(self_run[0])))
                seen_intents.append(sum(1 for e in events if e.event["kind"] == "EXTERNAL_INTENT"))
                payload = json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self_run = (self.run,)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        os.environ[ENDPOINT_ENV] = f"http://127.0.0.1:{server.server_port}/v1"
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        adapter = HttpApiAdapter(self._config("openai"))
        adapter.judge(messages=[{"role": "user", "content": "u"}],
                      run=self.run, ledger=self.ledger)
        self.assertEqual(seen_intents, [1],
                         "the durable EXTERNAL_INTENT must exist BEFORE the request arrives")
        self.assertEqual(self.ledger.metrics["logical_stage_calls"], 1)

    def test_unknown_provider_is_refused(self):
        with self.assertRaises(HttpApiError):
            HttpApiAdapter(self._config("some-random-gateway"))


if __name__ == "__main__":
    unittest.main()
