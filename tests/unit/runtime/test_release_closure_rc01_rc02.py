"""RC01/RC02 RED-GREEN: one-shot external calls and the frozen budget plan.

Each test drives the PRODUCTION adapter/ticket path against a real loopback
HTTP server (never a mocked Envelope). They are written to fail on the
pre-closure code (5708fa4): an unsettled replay was re-sent, a corrupt ledger
was treated as zero, rebuilt ledgers could expand frozen caps, the deadline was
not enforced, and missing usage was reported as 0.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from arena.adapters.http_api import HttpApiAdapter, HttpApiError
from arena.config import default_config
from arena.manifest import create_run
from arena.review.budget import BudgetLedger
from arena.runtime import lifecycle
from arena.runtime.events import replay
from arena.runtime.tickets import (
    TicketError,
    reserve_external_call,
    settle_external_call,
)

ENDPOINT_ENV = "ARENA_RC01_ENDPOINT"
KEY_ENV = "ARENA_RC01_KEY"
ROOT = Path(__file__).resolve().parents[3]


class _Capture:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.lock = threading.Lock()


def _serve(capture: _Capture, response: dict, *, delay: float = 0.0):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            with capture.lock:
                capture.requests.append({"path": self.path, "body": body})
            if delay:
                time.sleep(delay)
            payload = json.dumps(response).encode("utf-8")
            self.send_response(200)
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


class ReleaseClosureRc01Rc02Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        os.environ[KEY_ENV] = "rc01-test-key"
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.ledger = BudgetLedger(
            planned_logical_calls=4,
            hard_cap=6,
            ledger_path=self.run.run_dir / "budget-ledger.json",
            run_stream=lifecycle.run_stream(self.run),
            plan_metadata={"run_id": self.run.manifest["run_id"], "strategy": "race"},
        )

    def tearDown(self):
        os.environ.pop(ENDPOINT_ENV, None)
        os.environ.pop(KEY_ENV, None)
        self.tmp.cleanup()

    def _serve(self, response: dict, *, delay: float = 0.0) -> _Capture:
        capture = _Capture()
        server, thread = _serve(capture, response, delay=delay)
        os.environ[ENDPOINT_ENV] = f"http://127.0.0.1:{server.server_port}/v1"
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        return capture

    def _config(self, *, timeout: float = 10.0):
        config = default_config()
        config.http_api = {
            "endpoint_env": ENDPOINT_ENV,
            "api_key_env": KEY_ENV,
            "provider": "openai",
            "model": "m",
            "timeout_seconds": timeout,
            "max_output_bytes": 8192,
        }
        return config

    def _payloads(self, kind: str) -> list[dict]:
        return [
            record.event["payload"]
            for record in replay(lifecycle.run_stream(self.run))
            if record.event["kind"] == kind
        ]

    @staticmethod
    def _ok_response() -> dict:
        return {
            "model": "observed-m",
            "choices": [{"message": {"content": '{"ok": true}'}}],
            "usage": {"prompt_tokens": 11, "completion_tokens": 5},
        }

    # --- RC01: a durable intent is never a licence to re-send ---------------
    def test_unsettled_intent_is_not_resent_by_the_adapter(self):
        capture = self._serve(self._ok_response())
        reserve_external_call(
            self.run, self.ledger, stage="judge", kind="api",
            request={"model": "m", "messages": [{"role": "user", "content": "same"}]},
            operation_id="judge:case:r0",
        )
        # The pre-reserved intent belongs to the SAME operation the adapter will
        # derive, so the adapter must refuse before touching the wire.
        adapter = HttpApiAdapter(self._config())
        envelope = adapter.judge(
            messages=[{"role": "user", "content": "same"}],
            run_dir=self.run.run_dir,
            run=self.run,
            ledger=self.ledger,
            operation_id="judge:case",
        )
        self.assertEqual(envelope.status, "BLOCKED")
        self.assertEqual(capture.requests, [], "an unsettled intent must never be re-sent")
        self.assertEqual(len(self._payloads("EXTERNAL_INTENT")), 1)
        self.assertTrue(envelope.reason and "no resend" in envelope.reason)

    def test_settled_intent_is_not_resent_either(self):
        capture = self._serve(self._ok_response())
        adapter = HttpApiAdapter(self._config())
        first = adapter.judge(
            messages=[{"role": "user", "content": "same"}],
            run_dir=self.run.run_dir, run=self.run, ledger=self.ledger,
            operation_id="judge:settled",
        )
        self.assertEqual(first.status, "SUCCESS")
        self.assertEqual(len(capture.requests), 1)
        second = adapter.judge(
            messages=[{"role": "user", "content": "same"}],
            run_dir=self.run.run_dir, run=self.run, ledger=self.ledger,
            operation_id="judge:settled",
        )
        self.assertEqual(second.status, "BLOCKED")
        self.assertEqual(len(capture.requests), 1, "a settled operation must never be sent twice")

    def test_cross_process_same_operation_sends_once(self):
        capture = self._serve(self._ok_response(), delay=1.0)
        helper = ROOT / "tests" / "support" / "rc01_cross_process.py"
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "scripts")
        args = [
            sys.executable, str(helper), str(self.run.run_dir),
            self.run.manifest["run_id"], ENDPOINT_ENV, KEY_ENV,
        ]
        first = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with capture.lock:
                if capture.requests:
                    break
            time.sleep(0.02)
        else:
            first.kill()
            out_first, err_first = first.communicate(timeout=20)
            self.fail(f"first child never reached the server: out={out_first!r} err={err_first[-2000:]!r}")
        second = subprocess.Popen(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        out_first, err_first = first.communicate(timeout=20)
        out_second, err_second = second.communicate(timeout=20)
        self.assertEqual(first.returncode, 0, err_first)
        self.assertEqual(second.returncode, 0, err_second)
        self.assertEqual(len(capture.requests), 1, "two processes with one durable intent sent twice")
        self.assertIn('"status": "BLOCKED"', out_second)
        self.assertEqual(len(self._payloads("EXTERNAL_INTENT")), 1)
        self.assertEqual(len(self._payloads("EXTERNAL_RESULT")), 1)

    # --- RC02: the stream projection is the budget authority ----------------
    def test_corrupt_or_missing_ledger_is_rebuilt_not_zeroed(self):
        wide = BudgetLedger(
            planned_logical_calls=11, hard_cap=12,
            ledger_path=self.run.run_dir / "budget-ledger.json",
            run_stream=lifecycle.run_stream(self.run),
            plan_metadata={"run_id": self.run.manifest["run_id"], "strategy": "race"},
        )
        for index in range(11):
            reserve_external_call(
                self.run, wide, stage="stage", kind="api",
                request={"index": index}, operation_id=f"op-{index}",
            )
        self.assertEqual(wide.metrics["logical_stage_calls"], 11)
        wide._ledger_path.write_text("{not-json")
        rebuilt = BudgetLedger(
            planned_logical_calls=11, hard_cap=12,
            ledger_path=self.run.run_dir / "budget-ledger.json",
            run_stream=lifecycle.run_stream(self.run),
            plan_metadata={"run_id": self.run.manifest["run_id"], "strategy": "race"},
        )
        self.assertEqual(rebuilt.metrics["logical_stage_calls"], 11,
                         "a corrupt cache must be rebuilt from the event stream")
        reserve_external_call(
            self.run, rebuilt, stage="stage", kind="api",
            request={"index": 11}, operation_id="op-11",
        )
        with self.assertRaises(TicketError):
            reserve_external_call(
                self.run, rebuilt, stage="stage", kind="api",
                request={"index": 12}, operation_id="op-12",
            )
        self.assertEqual(len(self._payloads("EXTERNAL_INTENT")), 12)

    def test_rebuilt_ledger_cannot_expand_frozen_caps(self):
        tight = BudgetLedger(
            planned_logical_calls=1, hard_cap=1,
            ledger_path=self.run.run_dir / "budget-ledger.json",
            run_stream=lifecycle.run_stream(self.run),
            plan_metadata={"run_id": self.run.manifest["run_id"], "strategy": "race"},
        )
        reserve_external_call(
            self.run, tight, stage="stage", kind="api",
            request={"n": 1}, operation_id="one",
        )
        expanded = BudgetLedger(
            planned_logical_calls=99, hard_cap=99,
            ledger_path=self.run.run_dir / "budget-ledger.json",
            run_stream=lifecycle.run_stream(self.run),
            plan_metadata={"run_id": self.run.manifest["run_id"], "strategy": "race"},
        )
        with self.assertRaises(TicketError):
            reserve_external_call(
                self.run, expanded, stage="stage", kind="api",
                request={"n": 2}, operation_id="two",
            )
        self.assertEqual(len(self._payloads("EXTERNAL_INTENT")), 1)

    def test_frozen_deadline_blocks_new_calls(self):
        expired = BudgetLedger(
            planned_logical_calls=4, hard_cap=6, wall_clock_seconds=0,
            ledger_path=self.run.run_dir / "budget-ledger.json",
            run_stream=lifecycle.run_stream(self.run),
            plan_metadata={"run_id": self.run.manifest["run_id"], "strategy": "race"},
        )
        with self.assertRaises(TicketError):
            reserve_external_call(
                self.run, expired, stage="stage", kind="api",
                request={"n": 1}, operation_id="deadline-op",
            )
        self.assertEqual(self._payloads("EXTERNAL_INTENT"), [])

    def test_http_timeout_is_bounded_by_remaining_wall(self):
        self._serve(self._ok_response(), delay=4.0)
        expired_soon = BudgetLedger(
            planned_logical_calls=4, hard_cap=6, wall_clock_seconds=2,
            ledger_path=self.run.run_dir / "budget-ledger.json",
            run_stream=lifecycle.run_stream(self.run),
            plan_metadata={"run_id": self.run.manifest["run_id"], "strategy": "race"},
        )
        adapter = HttpApiAdapter(self._config(timeout=10))
        started = time.monotonic()
        with self.assertRaises(HttpApiError):
            adapter.judge(
                messages=[{"role": "user", "content": "slow"}],
                run_dir=self.run.run_dir, run=self.run, ledger=expired_soon,
                operation_id="judge:slow",
            )
        self.assertLess(time.monotonic() - started, 3.5,
                        "the frozen wall deadline must cap the HTTP attempt, not the 10s config")
        results = self._payloads("EXTERNAL_RESULT")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "unknown")
        self.assertTrue(results[0]["error_class"])

    def test_missing_usage_is_null_not_zero(self):
        self._serve({"choices": [{"message": {"content": "ok"}}]})
        adapter = HttpApiAdapter(self._config())
        envelope = adapter.judge(
            messages=[{"role": "user", "content": "no usage"}],
            run_dir=self.run.run_dir,
        )
        self.assertIsNone(envelope.usage["prompt_tokens"])
        self.assertIsNone(envelope.usage["completion_tokens"])
        self.assertIn(envelope.usage["classification"], {"estimated", "unknown"})


if __name__ == "__main__":
    unittest.main()
