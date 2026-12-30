"""S05/F-R03: the read-only evidence tools are real, bounded and server-bound.

The RED state had a protocol-level tool loop only in a unit test lambda: the
production evaluator never passed tools, there was no executor, and no
run_id/path/Shell gate existed. These tests exercise the actual executor and
the production ``HttpJudgeEvaluator -> HttpApiAdapter`` chain over loopback.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from arena.adapters.http_api import HttpApiAdapter, HttpApiError
from arena.config import default_config
from arena.evidence.ingest import ingest_snapshot
from arena.manifest import create_run
from arena.review.budget import BudgetLedger
from arena.review.evaluators import HttpJudgeEvaluator
from arena.review.tools import EvidenceToolScope, ToolError


def _server(answers: list[dict], capture: list[dict]):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            capture.append(body)
            answer = answers[min(len(capture) - 1, len(answers) - 1)]
            payload = json.dumps(answer).encode("utf-8")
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


class ToolScopeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.run = create_run(self.root, task_sha256="a" * 64, workspace_type="Document")
        self.workspace = self.run.run_dir / "workspaces" / "claude" / "input"
        self.workspace.mkdir(parents=True)
        (self.workspace / "notes.txt").write_text(
            "one\n5000 paid\nUNPAID 165.00\nfour\n", encoding="utf-8"
        )
        (self.workspace / "ledger.csv").write_text(
            "invoice,amount,payee\nINV002,5000.00,P001\nP006,6000.00,P006\n",
            encoding="utf-8",
        )
        (self.workspace / "contract.md").write_text(
            "# Contract\n\n## Payment\n\nThe cap is 5835.00.\n", encoding="utf-8"
        )
        self.snapshot = ingest_snapshot(self.run.run_dir, self.workspace)
        self.run_id = self.run.manifest["run_id"]
        self.summary = json.loads(
            (self.run.run_dir / "evidence" / "manifest-summary.json").read_text()
        )
        self.anchors = json.loads(
            (self.run.run_dir / "evidence" / "anchors.json").read_text()
        )
        self.anchor_id = sorted(self.anchors)[0]

    def tearDown(self):
        self.tmp.cleanup()

    def _file(self, relative: str) -> dict:
        return next(
            record for record in self.summary["files"]
            if record["relative_path"] == relative
        )

    def _scope(self) -> EvidenceToolScope:
        return EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run_id)

    def test_manifest_anchor_and_range_are_real_and_relative(self):
        scope = self._scope()
        manifest = scope.call("get_manifest", {"run_id": self.run_id})
        self.assertEqual(manifest["input_snapshot_id"], self.snapshot.input_snapshot_id)
        self.assertEqual({record["relative_path"] for record in manifest["files"]},
                         {"notes.txt", "ledger.csv", "contract.md"})
        self.assertNotIn(str(self.workspace), json.dumps(manifest),
                         "tool results never expose absolute host paths")

        anchor = scope.call("get_anchor", {"run_id": self.run_id, "anchor_id": self.anchor_id})
        self.assertEqual(anchor["anchor_id"], self.anchor_id)
        self.assertTrue(anchor["excerpt_or_value"])
        self.assertEqual(
            anchor["locator_payload"]["relative_path"],
            self._file_by_id(anchor["file_id"])["relative_path"],
        )
        self.assertNotIn(str(self.workspace), json.dumps(anchor))

        notes = self._file("notes.txt")
        text = scope.call("read_range", {
            "run_id": self.run_id,
            "file_id": notes["file_id"],
            "locator_type": "text",
            "locator_payload": {"line_start": 2, "line_end": 3},
        })
        self.assertEqual(text["excerpt"], "5000 paid\nUNPAID 165.00")
        self.assertEqual(text["source_sha256"], notes["sha256"])
        self.assertNotIn(str(self.workspace), json.dumps(text))

        ledger = self._file("ledger.csv")
        row = scope.call("read_range", {
            "run_id": self.run_id,
            "file_id": ledger["file_id"],
            "locator_type": "csv",
            "locator_payload": {"row_id": "r1"},
        })
        self.assertIn("INV002,5000.00,P001", row["excerpt"])

    def _file_by_id(self, file_id: str) -> dict:
        return next(record for record in self.summary["files"] if record["file_id"] == file_id)

    def test_check_result_returns_the_real_layer_and_outcome(self):
        check = {
            "check_id": "Ctest", "claim_id": "C1", "layer": "L2",
            "rule_version": "r", "inputs_hash": "h", "status": "verified",
            "expected": "5000.00", "actual": "5000.00", "reason": "row matches",
        }
        (self.run.run_dir / "evidence" / "checks.jsonl").write_text(
            json.dumps(check) + "\n", encoding="utf-8"
        )
        result = self._scope().call(
            "get_check_result", {"run_id": self.run_id, "check_id": "Ctest"}
        )
        self.assertEqual(result["layer"], "L2")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["actual"], "5000.00")

    def test_cross_run_shell_path_and_out_of_range_are_refused(self):
        scope = self._scope()
        notes = self._file("notes.txt")
        with self.assertRaises(ToolError):
            scope.call("get_manifest", {"run_id": "another-run"})
        with self.assertRaises(ToolError):
            scope.call("run_shell", {"run_id": self.run_id, "command": "id"})
        with self.assertRaises(ToolError):
            scope.call("read_range", {
                "run_id": self.run_id,
                "file_id": notes["file_id"],
                "locator_type": "text",
                "locator_payload": {"path": "/etc/passwd"},
            })
        with self.assertRaises(ToolError):
            scope.call("read_range", {
                "run_id": self.run_id,
                "file_id": notes["file_id"],
                "locator_type": "text",
                "locator_payload": {"line_start": 99999, "line_end": 100000},
            })
        ledger = self._file("ledger.csv")
        with self.assertRaises(ToolError):
            scope.call("read_range", {
                "run_id": self.run_id,
                "file_id": ledger["file_id"],
                "locator_type": "csv",
                "locator_payload": {"row_id": "r999"},
            })
        with self.assertRaises(ToolError):
            scope.call("get_anchor", {"run_id": self.run_id, "anchor_id": "A-does-not-exist"})

    def test_missing_hash_binding_and_arbitrary_git_commit_are_refused(self):
        notes = self._file("notes.txt")
        summary = json.loads(
            (self.run.run_dir / "evidence" / "manifest-summary.json").read_text()
        )
        for record in summary["files"]:
            if record["file_id"] == notes["file_id"]:
                record["sha256"] = None
        (self.run.run_dir / "evidence" / "manifest-summary.json").write_text(
            json.dumps(summary), encoding="utf-8"
        )
        scope = EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run_id)
        with self.assertRaises(ToolError):
            scope.call("read_range", {
                "run_id": self.run_id,
                "file_id": notes["file_id"],
                "locator_type": "text",
                "locator_payload": {"line_start": 1, "line_end": 2},
            })

        # A git locator may only read the run's frozen source head (or a commit
        # cited by a frozen anchor), never arbitrary repository history.
        scope = EvidenceToolScope.for_run(self.run.run_dir, run_id=self.run_id)
        (self.run.run_dir / "worker-runtime.json").write_text(json.dumps({
            "workers": [{"worker_id": "claude", "source_head": "a" * 40}],
        }), encoding="utf-8")
        with self.assertRaises(ToolError):
            scope.call("read_range", {
                "run_id": self.run_id,
                "file_id": notes["file_id"],
                "locator_type": "git",
                "locator_payload": {
                    "commit": "b" * 40,
                    "relative_path": "notes.txt",
                    "line_start": 1,
                    "line_end": 2,
                },
            })

    def test_production_evaluator_passes_tools_and_executes_a_round(self):
        capture: list[dict] = []
        anchor = self.anchors[self.anchor_id]
        answers = [
            {"model": "observed", "choices": [{"message": {"content": "", "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {
                    "name": "get_anchor",
                    "arguments": json.dumps({
                        "run_id": self.run_id, "anchor_id": self.anchor_id,
                    }),
                },
            }]}}]},
            {"model": "observed", "choices": [{"message": {"content": json.dumps({
                "claims": [{
                    "claim_id": "C1", "support": "supported", "sufficiency": "sufficient",
                    "supporting_refs": [self.anchor_id], "counter_refs": [],
                    "reason": "the tool result carries the real excerpt", "limitations": [],
                }],
            })}}]},
        ]
        server, thread = _server(answers, capture)
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        endpoint_env = "ARENA_S05_ENDPOINT"
        key_env = "ARENA_S05_KEY"
        os.environ[endpoint_env] = f"http://127.0.0.1:{server.server_port}/v1"
        os.environ[key_env] = "s05-local-test-key"
        self.addCleanup(os.environ.pop, endpoint_env, None)
        self.addCleanup(os.environ.pop, key_env, None)
        config = default_config()
        config.http_api = {
            "endpoint_env": endpoint_env, "api_key_env": key_env, "provider": "openai",
            "model": "s05-local", "timeout_seconds": 10, "max_output_bytes": 65536,
        }
        ledger = BudgetLedger(
            planned_logical_calls=4, hard_cap=8,
            ledger_path=self.run.run_dir / "budget-ledger.json",
        )
        evaluator = HttpJudgeEvaluator(
            HttpApiAdapter(config), run=self.run, ledger=ledger, max_tool_rounds=2,
        )
        result = evaluator(
            kind="evidence_domain", run_dir=self.run.run_dir,
            claims=[{"claim_id": "C1", "statement": "the payment was single"}],
        )
        self.assertEqual(result["claims"][0]["claim_id"], "C1")
        self.assertEqual(len(capture), 2)
        for request in capture:
            self.assertEqual(request["tools"][0]["function"]["name"], "get_manifest")
        follow_up = capture[1]["messages"]
        self.assertEqual(follow_up[-2]["role"], "assistant")
        self.assertEqual(follow_up[-2]["tool_calls"][0]["id"], "call_1")
        self.assertEqual(follow_up[-1]["role"], "tool")
        tool_result = json.loads(follow_up[-1]["content"])
        self.assertEqual(tool_result["anchor_id"], self.anchor_id)
        self.assertEqual(tool_result["excerpt_or_value"], anchor["excerpt_or_value"])
        self.assertEqual(ledger.metrics["api_requests"], 2)
        self.assertEqual(ledger.metrics["logical_stage_calls"], 1)
        self.assertEqual(ledger.metrics["tool_rounds"], 1)

    def _evaluator_with_first_tool(self, name: str, arguments: dict):
        capture: list[dict] = []
        answers = [{"model": "observed", "choices": [{"message": {"content": "", "tool_calls": [{
            "id": "call_bad", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)},
        }]}}]}]
        server, thread = _server(answers, capture)
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join(timeout=5)))
        endpoint_env = "ARENA_S05_ENDPOINT"
        key_env = "ARENA_S05_KEY"
        os.environ[endpoint_env] = f"http://127.0.0.1:{server.server_port}/v1"
        os.environ[key_env] = "s05-local-test-key"
        self.addCleanup(os.environ.pop, endpoint_env, None)
        self.addCleanup(os.environ.pop, key_env, None)
        config = default_config()
        config.http_api = {
            "endpoint_env": endpoint_env, "api_key_env": key_env, "provider": "openai",
            "model": "s05-local", "timeout_seconds": 10, "max_output_bytes": 65536,
        }
        ledger = BudgetLedger(planned_logical_calls=4, hard_cap=8)
        return HttpJudgeEvaluator(
            HttpApiAdapter(config), run=self.run, ledger=ledger, max_tool_rounds=2,
        ), capture

    def test_production_evaluator_refuses_shell_and_cross_run_tools(self):
        evaluator, capture = self._evaluator_with_first_tool(
            "run_shell", {"run_id": self.run_id, "command": "id"}
        )
        with self.assertRaises(ToolError):
            evaluator(kind="evidence_domain", role="tool-case-1", run_dir=self.run.run_dir,
                      claims=[{"claim_id": "C1", "statement": "x"}])
        self.assertEqual(len(capture), 1, "a refused tool must not trigger another request")

        evaluator, capture = self._evaluator_with_first_tool(
            "get_anchor",
            {"run_id": "different-run", "anchor_id": self.anchor_id},
        )
        with self.assertRaises(ToolError):
            evaluator(kind="evidence_domain", role="tool-case-2", run_dir=self.run.run_dir,
                      claims=[{"claim_id": "C2", "statement": "a different request"}])
        self.assertEqual(len(capture), 1)


if __name__ == "__main__":
    unittest.main()
