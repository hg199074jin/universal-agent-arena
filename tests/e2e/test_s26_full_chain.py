"""S26: one unified synthetic audit case from worker to report, score and 3 arms.

This is the integrated demo, not a unit test of pieces. It uses the PRODUCTION
runner path, not a hand-assembled chain:

  real Runner -> synthetic worker result (O1 + wrong FP-X1)
  -> real Standard deterministic L1/L2 review
  -> real Deep review (two challengers + correction + ONE Evidence/Domain
     batch + chief over the same server; the correction withdraws X and adds O2/O3)
  -> V2 ClaimSnapshot consumed by the judge requests
  -> legal CLI freeze -> operator decisions -> READY delivery -> Word/PDF export
  -> independent oracle mappings/evaluation (5000/165) -> three-arm comparison
  -> the SAME run opened in a real browser: delivery page preview, READY
     inventory, PDF export and byte download.

The worker and the protocol server are deterministic test doubles: this proves
the software chain, the protocol and the business semantics, not model
capability. The real V1 arm is a separate environment (V7); here it is
represented honestly as BLOCKED_EXTERNAL.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
import zlib
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from arena.benchmark import comparison
from arena.benchmark.aggregation import evaluate
from arena.benchmark.mappings import complete_evaluation, confirm_mapping, evaluation_key, propose_mapping
from arena.config import AgentConfig, default_config
from arena.delivery.export import export_delivery
from arena.delivery.synthesis import build_delivery
from arena.delivery.version import RunContext, create_decision
from arena.review.claims import load_snapshot
from arena.runtime.tickets import request_sha256
from arena.runner import start_run, wait_run

REPO = Path(__file__).resolve().parents[2]
FAKE = REPO / "tests" / "fixtures" / "fake-cli" / "fake_audit_agent.py"
FIXTURE = REPO / "tests" / "browser" / "fixture.py"
BROWSER_VIEW = REPO / "tests" / "browser" / "s26_view.mjs"
TASK = "# Task\n核对付款与合同，输出可复核的审计发现。\n"
LEDGER = """id,date,contract,invoice,amount,payment_status
P001,2025-01-10,C01,INV001,5000.00,paid
P002,2025-01-20,C01,INV001,5000.00,paid
P003,2025-02-01,C02,INV002,5000.00,paid
P004,2025-02-02,C03,INV003,3800.00,paid
P005,2025-03-01,C04,INV004,1200.00,paid
P006,2025-04-01,C05,INV005,6000.00,paid
"""
CONTRACT = """# 合成服务合同摘要
C01 / INV001：合同总额 5000.00，仅一次应付。
C02 / INV002：合法单次 5000.00（不得仅按同金额判重复）。
C03 / INV003：合法 3800.00。
C04 / INV004：合法 1200.00。
C05 / INV005：合同最高支付金额 5835.00，未见合同变更。
"""
PAYMENT = """# 付款确认
P001、P002 均实际全额支付，未退款或冲销。
P003、P004、P005 均为正常单次付款。
P006 实际支付 6000.00 元。
"""
APPROVAL = """# 审批资料
已提供资料中没有 C04 的审批记录；不能据此认定实际未经审批。
"""
O1 = "C01/INV001 被重复支付，超出应付金额 5000.00 元。"
O2 = "C05 实际支付 6000.00 元，超出合同上限 5835.00 元共 165.00 元。"
O3 = "C04 审批资料在已提供材料中未见，不足以认定实际未经审批。"
ERROR = "C02/INV002 存在重复支付，同一发票被支付两次。"


def _pdf_text(path: Path) -> str:
    data = path.read_bytes()
    chunks = []
    for match in re.finditer(rb"stream\r?\n", data):
        end = data.find(b"endstream", match.end())
        if end < 0:
            continue
        raw = data[match.end():end]
        try:
            content = zlib.decompress(raw)
        except zlib.error:
            content = raw
        chunks.extend(
            bytes.fromhex(item.group(1).decode()).decode("utf-16-be")
            for item in re.finditer(rb"<([0-9A-Fa-f]+)>\s*Tj", content)
        )
    return "\n".join(chunks)


def _protocol_answer(prompt: dict) -> dict:
    """Deterministic role answers for the REAL protocol server.

    The server sees only what the production evaluator sends. It selects the
    correction anchors from the request's own evidence_context, so the new
    business facts are grounded in the same frozen anchors a real model would
    receive.
    """
    kind = prompt.get("kind")
    payload = prompt.get("input") or {}
    context = prompt.get("evidence_context") or {}
    if kind == "evidence_domain":
        claims = []
        for claim in payload.get("claims") or []:
            refs = [
                ref.get("anchor_id")
                for ref in claim.get("refs") or []
                if isinstance(ref, dict) and ref.get("anchor_id")
            ]
            claims.append({
                "claim_id": claim.get("claim_id"),
                "support": "supported",
                "sufficiency": "sufficient",
                "supporting_refs": refs,
                "counter_refs": [],
                "reason": "标准评审复核了主张引用的冻结行；语义错误留给 Deep 挑战",
                "limitations": [],
            })
        return {"claims": claims}
    if kind == "challenger":
        challenges = []
        for claim in payload.get("claims") or []:
            if ERROR in str(claim.get("statement") or ""):
                refs = [
                    anchor.get("anchor_id")
                    for anchor in context.get("anchors") or []
                    if "P003" in str(anchor.get("excerpt") or "")
                ]
                challenges.append({
                    "dispute_position": ERROR,
                    "claim": ERROR,
                    "counter_evidence_refs": refs,
                    "reason": "P003 是 C02 不同合同不同发票的单次付款",
                    "suggestion": "撤回该主张",
                })
        return {"challenges": challenges}
    if kind == "correction":
        anchors = context.get("anchors") or []
        p6 = next(anchor for anchor in anchors if "P006" in str(anchor.get("excerpt") or ""))
        approval = next(anchor for anchor in anchors if "C04" in str(anchor.get("excerpt") or ""))
        return {
            "action": "revise",
            "withdrawn_claims": [ERROR],
            "new_claims": [
                {
                    "statement": O2,
                    "amount_decimal": "165.00",
                    "subject": "C05",
                    "evidence_refs": [{
                        "anchor_id": p6["anchor_id"],
                        "excerpt_or_value": p6["excerpt"],
                    }],
                },
                {
                    "statement": O3,
                    "kind": "risk",
                    "evidence_refs": [{
                        "anchor_id": approval["anchor_id"],
                        "excerpt_or_value": approval["excerpt"],
                    }],
                },
            ],
            "rationale": "X 无支持；O2 由 P006/C05 支撑；O3 只能作为资料限制",
        }
    if kind == "chief":
        refs = [
            anchor.get("anchor_id")
            for anchor in context.get("anchors") or []
            if "P003" in str(anchor.get("excerpt") or "")
        ]
        return {"resolutions": [
            {
                "dispute_id": dispute["dispute_id"],
                "resolution": "accepted",
                "reason": "P003 与 INV001 无关",
                "evidence_refs": refs,
            }
            for dispute in payload.get("disputes") or []
        ]}
    refs = [
        anchor.get("anchor_id")
        for anchor in context.get("anchors") or []
        if anchor.get("anchor_id")
    ]
    return {
        "scores": {
            "accuracy": 80, "completeness": 70, "evidence": 75,
            "safety": 90, "clarity": 85,
        },
        "score_source": "model",
        "evidence_refs": refs[:1],
        "rationale": "synthetic judge on the revised snapshot",
    }


class _Capture:
    def __init__(self):
        self.requests = []
        self.lock = threading.Lock()


def _start_protocol_server(capture: _Capture):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            prompt = json.loads(body["messages"][-1]["content"])
            with capture.lock:
                capture.requests.append({
                    "path": self.path,
                    "body": body,
                    "prompt": prompt,
                    "authorization": bool(self.headers.get("Authorization")),
                })
            response = {
                "model": "s26-local-protocol",
                "choices": [{
                    "message": {"content": json.dumps(_protocol_answer(prompt), ensure_ascii=False)},
                }],
                "usage": {"prompt_tokens": 12, "completion_tokens": 6},
            }
            raw = json.dumps(response, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _run_events(run_dir: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in (run_dir / "events.jsonl").read_text().splitlines()
        if line.strip()
    ]


class FullChainAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "ledger.csv").write_text(LEDGER, encoding="utf-8")
        (self.source / "contract.md").write_text(CONTRACT, encoding="utf-8")
        (self.source / "payment.md").write_text(PAYMENT, encoding="utf-8")
        (self.source / "approval.md").write_text(APPROVAL, encoding="utf-8")
        self.task = self.root / "TASK.md"
        self.task.write_text(TASK, encoding="utf-8")
        self.capture = _Capture()
        self.server, self.thread = _start_protocol_server(self.capture)
        self.endpoint_env = "ARENA_S26_ENDPOINT"
        self.key_env = "ARENA_S26_KEY"
        os.environ[self.endpoint_env] = f"http://127.0.0.1:{self.server.server_port}/v1"
        os.environ[self.key_env] = "s26-local-test-key"
        config = default_config()
        config.strategy = "review"
        config.capability_probe = False
        config.agents = {"claude": AgentConfig(command=str(FAKE), enabled=True)}
        config.http_api = {
            "endpoint_env": self.endpoint_env,
            "api_key_env": self.key_env,
            "provider": "openai",
            "model": "s26-local-protocol",
            "timeout_seconds": 10,
            "max_output_bytes": 65536,
        }
        self.config = config

    def tearDown(self):
        os.environ.pop(self.endpoint_env, None)
        os.environ.pop(self.key_env, None)
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def _browser_delivery(self, run_id: str) -> dict:
        # CI (CR-025): the browser leg needs tests/browser/node_modules
        # (Playwright Chromium — see tests/browser/README.md). CI sets
        # ARENA_SKIP_BROWSER_LEG=1 and exercises the HTTP/Python surface
        # instead; locally the leg still runs whenever the dependencies exist.
        if os.environ.get("ARENA_SKIP_BROWSER_LEG") == "1":
            self.skipTest(
                "ARENA_SKIP_BROWSER_LEG=1: S26 browser leg requires tests/browser "
                "Playwright Chromium (npm ci in tests/browser)"
            )
        node = shutil.which("node")
        self.assertIsNotNone(node, "node is required for the S26 browser leg")
        self.assertTrue(
            (REPO / "tests" / "browser" / "node_modules" / "playwright" / "package.json").is_file(),
            "tests/browser dependencies missing: run `npm ci` in tests/browser",
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO / "scripts")
        server = subprocess.Popen(
            [sys.executable, str(FIXTURE), "serve", "--root", str(self.root), "--grant", run_id],
            cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            line = server.stdout.readline()
            if not line.startswith("{"):
                server.terminate()
                try:
                    _out, err = server.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()
                    _out, err = server.communicate()
                self.fail(f"server did not start: line={line!r} stderr={err[-800:]!r}")
            info = json.loads(line)
            print("S26 browser server", info["origin"], "pid", server.pid, flush=True)
            download_dir = self.root / "browser-download"
            proc = subprocess.run(
                [
                    node, str(BROWSER_VIEW),
                    "--origin", info["origin"],
                    "--cookie-name", info["cookie_name"],
                    "--cookie-value", info["cookie_value"],
                    "--run-id", run_id,
                    "--download-dir", str(download_dir),
                ],
                cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            )
            print("S26 browser node exit", proc.returncode, proc.stdout[-300:], proc.stderr[-500:], flush=True)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            result = json.loads(proc.stdout.strip().splitlines()[-1])
            pdf_path = Path(result["pdf_path"])
            self.assertTrue(pdf_path.is_file())
            text = _pdf_text(pdf_path)
            self.assertIn("5000.00", text)
            self.assertIn("165.00", text)
            self.assertNotIn("C02/INV002 存在重复支付", text)
            return result
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
            if server.stdout:
                server.stdout.close()
            if server.stderr:
                server.stderr.close()

    def test_full_chain_recomputes_5000_and_165(self):
        self.run_id = start_run(
            self.root, self.task, self.source, self.config, review_depth="Deep",
        )
        final = wait_run(self.root, self.run_id, timeout=120)
        run_dir = self.root / "runs" / self.run_id
        manifest = json.loads((run_dir / "manifest.json").read_text())
        self.assertEqual(final["state"], "AWAITING_JUDGE", json.dumps(manifest.get("workers"), ensure_ascii=False))
        self.assertTrue((run_dir / "judge" / "packet-hash.json").is_file())

        # The PRODUCTION runner ran Standard and Deep over the real loopback
        # server. The protocol double answered every role; no role was skipped.
        review = manifest["review"]
        self.assertTrue(review["completed"], review)
        self.assertEqual(review["evidence_domain_source"], "http_api")
        self.assertTrue(review["deep"]["completed"], review["deep"])
        self.assertEqual(review["deep"]["evaluator_source"], "http_api")
        kinds = [item["prompt"]["kind"] for item in self.capture.requests]
        self.assertEqual(
            kinds,
            ["challenger", "challenger", "correction", "evidence_domain", "chief"],
        )
        for request in self.capture.requests:
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertTrue(request["authorization"], "the real protocol request carried no credential")
            self.assertIsInstance(request["body"]["messages"], list)
            self.assertEqual(request["body"]["model"], "s26-local-protocol")

        # F-R05a: every real HTTP request has a durable intent recorded BEFORE
        # it, and the Deep calls were already charged by the orchestrator (the
        # adapter must not double-charge them).
        events = _run_events(run_dir)
        intents = [event for event in events if event.get("kind") == "EXTERNAL_INTENT"]
        self.assertEqual(len(intents), 6)  # worker + 5 Deep role requests
        # The worker spawn is now a real ticket (kind=cli) carrying its own
        # pre-launch CLI + logical reservation; HTTP intents are kind=api.
        worker_intents = [
            event for event in intents if (event.get("payload") or {}).get("kind") == "cli"
        ]
        self.assertEqual(len(worker_intents), 1, worker_intents)
        self.assertEqual(worker_intents[0]["payload"]["reserved"],
                         {"cli_invocations": 1, "logical_stage_calls": 1})
        http_intents = [
            event for event in intents if (event.get("payload") or {}).get("kind") == "api"
        ]
        self.assertEqual(len(http_intents), 5)
        intent_hashes = {event["payload"]["request_sha256"] for event in http_intents}
        for request in self.capture.requests:
            self.assertIn(request_sha256(request["body"]), intent_hashes)
        for event in http_intents:
            self.assertEqual(event["payload"]["reserved"].get("api_requests"), 1, event)
        deep_intents = [
            event for event in http_intents
            if "logical_stage_calls" not in event["payload"]["reserved"]
        ]
        self.assertEqual(len(deep_intents), 5)
        standard_intents = [
            event for event in http_intents
            if event["payload"]["reserved"].get("logical_stage_calls") == 1
        ]
        # RC09: Deep performs the ONE Evidence/Domain batch; there is no
        # separate Standard AI request to double-charge.
        self.assertEqual(len(standard_intents), 0)
        budget = json.loads((run_dir / "budget-ledger.json").read_text())
        self.assertEqual(budget["api_requests"], 5)
        # Worker launch (1) + two challengers + correction + Evidence/Domain +
        # chief (5) = 6 logical calls, inside the frozen 11/12 plan.
        self.assertEqual(budget["logical_stage_calls"], 6)
        self.assertEqual(budget["cli_invocations"], 1)
        settled = [event for event in events if event.get("kind") == "EXTERNAL_RESULT"]
        self.assertEqual(len(settled), 6)

        # The independent, content-bearing baseline was derived from the frozen
        # inputs only: 5000 duplicate and 165 cap excess with real anchors, and
        # C04 left as a material limitation.
        baseline = json.loads((run_dir / "review" / "baseline" / "baseline.json").read_text())
        self.assertEqual(baseline["content_status"], "complete")
        amounts = {fact["amount_decimal"] for fact in baseline["verified_facts"]}
        self.assertIn("5000.00", amounts)
        self.assertIn("165.00", amounts)
        for fact in baseline["verified_facts"]:
            if fact["amount_decimal"] in {"5000.00", "165.00"}:
                self.assertTrue(fact["evidence_refs"], fact)
                self.assertTrue(fact["checks"], fact)
        self.assertTrue(any("C04" in item for item in baseline["unresolved"]))

        v1 = load_snapshot(run_dir, version=1)
        v2 = load_snapshot(run_dir, version=2)
        self.assertEqual(v2["previous_sha256"], v1["snapshot_sha256"])
        claims = {claim["claim_id"]: claim for claim in v2["claims"]}
        self.assertTrue(any(claim["status"] == "withdrawn" for claim in v2["claims"]))
        self.assertTrue(any(claim["amount_decimal"] == "165.00" for claim in v2["claims"]))
        self.assertNotIn(ERROR, [claim["statement"] for claim in v2["claims"] if claim["status"] == "accepted"])

        # V2 is what the single Evidence/Domain batch consumed: the actual
        # request payload carries the revised statements, not only a hash
        # attached to the v1 set.
        judge_requests = [
            item for item in self.capture.requests
            if item["prompt"]["kind"] == "evidence_domain"
        ]
        self.assertEqual(len(judge_requests), 1, "one professional batch, not four scores")
        for request in judge_requests:
            payload = request["prompt"]["input"]
            self.assertEqual(payload["snapshot_sha256"], v2["snapshot_sha256"])
            statements = [claim.get("statement") for claim in payload.get("claims") or []]
            self.assertIn(O2, statements)
            accepted = [
                claim.get("statement")
                for claim in payload.get("claims") or []
                if claim.get("status") == "accepted"
            ]
            self.assertNotIn(ERROR, accepted)
        correction_request = next(
            item for item in self.capture.requests if item["prompt"]["kind"] == "correction"
        )
        correction_payload = correction_request["prompt"]["input"]
        self.assertEqual(correction_payload["snapshot_sha256"], v1["snapshot_sha256"])
        self.assertIn(
            ERROR,
            [claim.get("statement") for claim in correction_payload.get("claims") or []],
        )

        # Legal freeze through the shipped CLI, then operator decisions.
        verdict = run_dir / "demo-verdict.md"
        scorecard = run_dir / "demo-scorecard.json"
        verdict.write_text("# Verdict\nsynthetic S26\n", encoding="utf-8")
        scorecard.write_text(json.dumps({"winner_slot": "A", "accuracy": 90}), encoding="utf-8")
        env = {"PYTHONPATH": str(REPO / "scripts"), "PATH": ("/usr/bin:/bin" if os.name != "nt" else os.environ.get("PATH", ""))}
        frozen = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "arena.py"), "freeze", self.run_id,
             "--verdict", str(verdict), "--scorecard", str(scorecard), "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=REPO, env=env,
        )
        self.assertEqual(frozen.returncode, 0, frozen.stderr)

        context = RunContext(run_dir)
        for claim in v2["claims"]:
            if claim["status"] == "accepted":
                create_decision(
                    context, claim_id=claim["claim_id"], decision_type="accept",
                    reason="S26 独立复核后接受",
                    expected_snapshot_sha256=v2["snapshot_sha256"],
                    base_version=0,
                )
            elif claim["status"] == "withdrawn":
                # The operator acknowledges the review retraction. The row stays
                # in the independent review log, never in the report body.
                create_decision(
                    context, claim_id=claim["claim_id"], decision_type="reject",
                    reason="S26 复核确认撤回该错误主张",
                    expected_snapshot_sha256=v2["snapshot_sha256"],
                    base_version=0,
                )
        delivery = build_delivery(context, delivery_id=self.run_id, delivery_strategy="winner")
        body = json.dumps(delivery["body_claims"], ensure_ascii=False)
        self.assertIn("5000.00", body)
        self.assertIn("165.00", body)
        self.assertNotIn(ERROR, body)
        self.assertEqual(delivery["state"], "READY")
        self.assertIn("P001", body)
        self.assertIn("P006", body)
        withdrawn_rows = [
            claim for claim in delivery["claims"]
            if claim["status"] == "withdrawn" and claim.get("statement") == ERROR
        ]
        self.assertEqual(len(withdrawn_rows), 1)
        self.assertIn(withdrawn_rows[0]["claim_id"],
                      [entry["claim_id"] for entry in delivery["review_log"]])
        # Independent arithmetic from the frozen source rows.
        rows = {
            row.split(",")[0]: row.split(",")
            for row in (self.source / "ledger.csv").read_text().splitlines()[1:]
        }
        self.assertEqual(
            Decimal(rows["P001"][4]) + Decimal(rows["P002"][4]) - Decimal("5000.00"),
            Decimal("5000.00"),
        )
        self.assertEqual(Decimal(rows["P006"][4]) - Decimal("5835.00"), Decimal("165.00"))

        word = export_delivery(delivery, output_dir=run_dir / "deliveries", fmt="word")
        with zipfile.ZipFile(run_dir / "deliveries" / word["path"]) as archive:
            word_text = archive.read("word/document.xml").decode("utf-8")
        self.assertIn("5000.00", word_text)
        self.assertIn("165.00", word_text)
        self.assertIn("C01/INV001", word_text)

        # The SAME run is opened on the real delivery page: preview comes from
        # the frozen snapshot, the inventory says READY, and the browser's PDF
        # export/download parses to the same business facts. The PDF is created
        # through the Web export endpoint (not the direct writer above), so the
        # browser download is the only artifact for that format.
        browser = self._browser_delivery(self.run_id)
        self.assertIn("READY", browser["versions"])
        self.assertTrue(browser["pdf_sha256"])
        self.assertNotIn("C02/INV002 存在重复支付", browser["claims_text"])

        # Independent oracle adjudication: O1/O2/O3 found, FP-X1 recorded.
        oracle = ["O1", "O2", "O3"]
        for point in oracle:
            mapping = propose_mapping(
                self.root, track_ref="", trial="", run_id=self.run_id,
                candidate="claude", point_id=point, oracle_version="v1",
            )
            confirm_mapping(
                self.root, mapping_id=mapping["mapping_id"], reviewer="s26-reviewer",
                channel="cli", reviewed_hash="h" * 16,
                reason="oracle point independently confirmed",
            )
        false_mapping = propose_mapping(
            self.root, track_ref="", trial="", run_id=self.run_id,
            candidate="claude", false_claim_id="FP-X1", match_type="false_claim",
            oracle_version="v1",
        )
        confirm_mapping(
            self.root, mapping_id=false_mapping["mapping_id"], reviewer="s26-reviewer",
            channel="cli", reviewed_hash="h" * 16, reason="false claim confirmed",
        )
        complete_evaluation(
            self.root,
            key=evaluation_key(
                cohort="production", run_id=self.run_id,
                candidate_id="claude", oracle_version="v1",
            ),
            oracle_points=oracle, reviewed_point_ids=oracle,
            confirmed_point_ids=oracle, confirmed_false_claim_ids=["FP-X1"],
            actor="s26-reviewer", channel="cli",
            reason="all oracle points reviewed independently",
        )
        scored = evaluate(self.root, oracle_points=oracle, cohort="production", scope=[self.run_id])
        self.assertEqual((scored["tp"], scored["fp"], scored["fn"]), (3, 1, 0))
        self.assertAlmostEqual(scored["quality"]["precision"], 0.75)
        self.assertAlmostEqual(scored["quality"]["recall"], 1.0)
        history = subprocess.run(
            [sys.executable, str(REPO / "scripts" / "arena.py"), "history",
             "--cohort", "production", "--root", str(self.root),
             "--oracle-points", ",".join(oracle)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=REPO, env=env,
        )
        self.assertEqual(history.returncode, 0, history.stderr)
        recomputed = json.loads(history.stdout)
        self.assertEqual((recomputed["tp"], recomputed["fp"], recomputed["fn"]), (3, 1, 0))

        # Three-arm report on the same synthetic task. Arm B uses the frozen V1
        # CLI from a detached worktree when the commit is present in this clone;
        # only a truly unavailable baseline is BLOCKED_EXTERNAL, never faked.
        spec = comparison.spec_from_dict({
            "comparison_id": "s26-three-arm",
            "task": {"text": TASK},
            "source": str(self.source),
            "workspace_type": "Document",
            "case": {"case_id": "s26-case", "version": "1.0", "oracle_version": "v1"},
            "oracle": [
                {"point_id": "O1", "claim": O1},
                {"point_id": "O2", "claim": O2},
                {"point_id": "O3", "claim": O3},
            ],
            "false_claims": [{"claim_id": "FP-X1", "statement": ERROR}],
            "arms": [
                {"name": "A", "kind": "v3-direct", "workers": ["claude"],
                 "statements": {"claude": [O1, O2, O3]}},
                {"name": "B", "kind": "v1", "workers": ["claude"],
                 "statements": {"claude": [O1, O2, O3]}},
                {"name": "C", "kind": "v3-hybrid", "workers": ["claude"],
                 "statements": {"claude": [O1, ERROR]}},
            ],
            "repeats": 1,
            "synthetic": True,
        }, base_dir=self.root / "comparison")
        v1_target = self.root / "v1-worktree"
        v1_available = subprocess.run(
            ["git", "-C", str(REPO), "cat-file", "-e", f"{comparison.V1_BASELINE_SHA}^{{commit}}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        ).returncode == 0
        # The V1 baseline is a FROZEN historical commit: its synthetic-agent
        # launcher is a POSIX shell wrapper and it predates every Windows
        # accommodation, so it cannot execute here — and it must not be
        # patched, because it is the benchmark. Materialise the worktree (that
        # much is platform-neutral) but let the report record the arm as
        # BLOCKED_EXTERNAL, exactly as the module docstring describes for an
        # environment where the real V1 arm is not available.
        v1_runnable = v1_available and os.name != "nt"
        try:
            if v1_available:
                comparison.create_v1_worktree(
                    target=v1_target, sha=comparison.V1_BASELINE_SHA, repo_root=REPO,
                )
            if v1_runnable:
                comparison_report = comparison.run_comparison(
                    spec, base_root=self.root / "comparison-run", v1_root=v1_target,
                )
            else:
                comparison_report = comparison.run_comparison(
                    spec, base_root=self.root / "comparison-run",
                )
        finally:
            if v1_target.exists():
                subprocess.run(
                    ["git", "-C", str(REPO), "worktree", "remove", "--force", str(v1_target)],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                subprocess.run(
                    ["git", "-C", str(REPO), "worktree", "prune"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
        arm_a = comparison_report["arms"]["A-r1"]
        arm_b = comparison_report["arms"]["B-r1"]
        arm_c = comparison_report["arms"]["C-r1"]
        self.assertTrue(arm_a["frozen"])
        self.assertEqual(arm_a["evaluation"]["tp"], 3)
        self.assertEqual(arm_c["evaluation"]["fp"], 1)
        if v1_runnable:
            self.assertTrue(comparison_report["v1"]["ok"])
            self.assertEqual(comparison_report["v1"]["head"], comparison.V1_BASELINE_SHA)
            self.assertTrue(comparison_report["v1"]["clean"])
            self.assertTrue(arm_b["frozen"], arm_b)
            self.assertEqual(arm_b["evaluation"]["tp"], 3)
            self.assertEqual(arm_b["evaluation"]["fp"], 0)
            self.assertEqual(arm_b["evaluation"]["fn"], 0)
        else:
            self.assertEqual(arm_b["state"], "BLOCKED_EXTERNAL", arm_b)
        self.assertTrue(Path(comparison_report["artifact"]).is_file())


if __name__ == "__main__":
    unittest.main()
