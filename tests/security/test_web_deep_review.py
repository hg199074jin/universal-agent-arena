"""BB03/BB-T09/T10: review projection API + exports + apply web contract."""
import hashlib
import http.client
import json
import re
import subprocess
import unittest
import tempfile
import threading
import time
import zlib
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.delivery.version import (
    RunContext,
    create_delivery_version,
    mark_delivery_ready,
)
from arena.web import handles
from arena.web.app import create_server

FAKE_AGENT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pdf_text_layer(path: Path) -> str:
    data = path.read_bytes()
    texts: list[str] = []
    for match in re.finditer(rb"stream\r?\n", data):
        end = data.find(b"endstream", match.end())
        if end < 0:
            continue
        raw = data[match.end():end]
        try:
            content = zlib.decompress(raw)
        except zlib.error:
            content = raw
        for literal in re.finditer(rb"<([0-9A-Fa-f]+)>\s*Tj", content):
            texts.append(bytes.fromhex(literal.group(1).decode("ascii")).decode("utf-16-be"))
    return "\n".join(texts)


class DeepReviewApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "notes.md").write_text("# Notes\nPayment due within 30 days.\n")
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.base = f"http://127.0.0.1:{self.port}"
        self.cookie = None
        self.csrf = None
        self.last_headers = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": self.base}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        self.last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def _exchange(self):
        status, body = self.request("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def _create_run(self, key="create-1"):
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": key,
            },
        )
        self.assertEqual(status, 201, body)
        return body["run_id"]

    def test_review_projection_and_exports(self):
        self._exchange()
        run_id = self._create_run()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status_body.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                break
            time.sleep(0.5)
        status, review = self.request("GET", f"/api/v1/runs/{run_id}/review")
        self.assertEqual(status, 200)
        for key in ("disputes", "arbitration_versions", "judge_reviews", "pending"):
            self.assertIn(key, review)

    def test_exports_returns_201_for_a_ready_delivery(self):
        self._exchange()
        run_id = self._create_run()
        self._make_ready_delivery(run_id, [1])
        _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
        status, exported = self.request("POST", f"/api/v1/runs/{run_id}/exports", {"expected_version": status_body.get("version"), "key": "k", "format": "pdf"})
        self.assertEqual(status, 201, exported)
        self.assertIn("sha256", exported)
        self.assertEqual(exported["download_url"], f"/api/v1/runs/{run_id}/exports/{exported['export_id']}")

    # ---- Round-3 P1-1: _export_impl must honor requested_version ----

    def _version(self, run_id):
        return len((self.root / "runs" / run_id / "events.jsonl").read_text().splitlines())

    def _make_ready_delivery(self, run_id, versions):
        """Create delivery versions through the PRODUCTION API.

        RC03: a hand-written READY record has no frozen creation event, so the
        export path now (correctly) refuses it. The fixture therefore allocates
        versions and marks READY via the same functions the Web/CLI use.
        """
        run_dir = self.root / "runs" / run_id
        context = RunContext(run_dir)
        deliveries = run_dir / "deliveries"
        version_dir = deliveries / run_id
        version_dir.mkdir(parents=True, exist_ok=True)
        wanted = set(versions)
        for v in range(1, max(versions) + 1):
            created = create_delivery_version(
                context, delivery_id=run_id, strategy="winner"
            )
            if created["version"] != v:
                raise AssertionError(f"expected version {v}, got {created['version']}")
            if v not in wanted:
                continue
            doc = {
                "delivery_id": run_id,
                "version": v,
                "claims": [{"claim_id": f"c-v{v}", "status": "included"}],
            }
            json_text = json.dumps(doc, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
            md_text = f"# delivery v{v}\n"
            # LF on every platform: the hashes below cover these exact bytes.
            (version_dir / f"v{v}.json").write_text(json_text, newline="\n")
            (version_dir / f"v{v}.md").write_text(md_text, newline="\n")
            mark_delivery_ready(
                context,
                delivery_id=run_id,
                version=v,
                artifact_hashes={
                    "json_file_sha256": _sha(json_text.encode("utf-8")),
                    "md_file_sha256": _sha(md_text.encode("utf-8")),
                },
                validation={"valid": True, "problems": [], "unresolved": []},
            )

    def _wait_terminal(self, run_id, timeout=30):
        deadline = time.monotonic() + timeout
        terminal = {"AWAITING_JUDGE", "COMPLETED", "FAILED", "INTERRUPTED"}
        while time.monotonic() < deadline:
            status, body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status == 200 and (
                body.get("state") in terminal
                or body.get("authoritative_state") in terminal
            ):
                return body
            time.sleep(0.05)
        self.fail(f"run {run_id} did not reach a terminal/awaiting-judge state")

    def _run_with_deliveries(self, key, versions):
        self._exchange()
        run_id = self._create_run(key)
        # The just-started fake runner can append worker events while the test
        # creates deliveries; snapshotting the event count before it settles
        # makes expected_version drift under load. Wait for a stable state,
        # then create the delivery versions.
        self._wait_terminal(run_id)
        self._make_ready_delivery(run_id, versions)
        return run_id

    def test_exports_honor_requested_version(self):
        run_id = self._run_with_deliveries("exp-ver-1", [1, 2, 10])
        status, exported = self.request(
            "POST", f"/api/v1/runs/{run_id}/exports",
            {"expected_version": self._version(run_id), "key": "k", "format": "pdf", "version": 10},
        )
        self.assertEqual(status, 201, exported)
        self.assertEqual(exported["version"], 10)
        text = _pdf_text_layer(self.root / "runs" / run_id / "deliveries" / exported["path"])
        self.assertIn("c-v10", text)
        self.assertNotIn("c-v1 ", text)
        # RC03: v1 was superseded by the later READY versions; it is no longer
        # exportable as the current product even when explicitly requested.
        status, stale = self.request(
            "POST", f"/api/v1/runs/{run_id}/exports",
            {"expected_version": self._version(run_id), "key": "k2", "format": "pdf", "version": 1},
        )
        self.assertIn(status, {409, 422}, stale)
        self.assertEqual(stale["error_code"], "EXPORT_REFUSED")

    def test_exports_without_version_pick_highest_integer(self):
        # Lexicographic sort would pick v2 over v10; the highest integer wins.
        run_id = self._run_with_deliveries("exp-ver-2", [2, 10])
        status, exported = self.request(
            "POST", f"/api/v1/runs/{run_id}/exports",
            {"expected_version": self._version(run_id), "key": "k", "format": "pdf"},
        )
        self.assertEqual(status, 201, exported)
        self.assertEqual(exported["version"], 10)

    def test_exports_refuse_missing_version(self):
        run_id = self._run_with_deliveries("exp-ver-3", [1])
        status, body = self.request(
            "POST", f"/api/v1/runs/{run_id}/exports",
            {"expected_version": self._version(run_id), "key": "k", "format": "pdf", "version": 99},
        )
        self.assertIn(status, {404, 409})
        self.assertIn(body["error_code"], {"NOT_FOUND", "STATE_CONFLICT"})

    def test_exports_refuse_corrupt_version_json(self):
        run_id = self._run_with_deliveries("corrupt-ver", [1])
        (self.root / "runs" / run_id / "deliveries" / run_id / "v1.json").write_text("{not json")
        status, body = self.request(
            "POST", f"/api/v1/runs/{run_id}/exports",
            {"expected_version": self._version(run_id), "key": "k", "format": "pdf"},
        )
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error_code"], "STREAM_CORRUPT")

    def test_exports_refuse_glob_and_traversal_delivery_id(self):
        run_id = self._run_with_deliveries("exp-ver-4", [1])
        for bad in ("*", "../" + run_id):
            status, body = self.request(
                "POST", f"/api/v1/runs/{run_id}/exports",
                {"expected_version": self._version(run_id), "key": "k", "format": "pdf", "delivery_id": bad},
            )
            self.assertIn(status, {409, 422}, (bad, body))
            self.assertIn("delivery_id", body["message"])
        self.assertFalse((self.root / "runs" / run_id / f"{run_id}-v1.pdf").exists())

    # ---- Round-3 P1-2: L4 pending items must carry real evidence refs ----

    def test_review_pending_projects_real_l3_l4_refs(self):
        self._exchange()
        run_id = self._create_run("review-refs-1")
        run_dir = self.root / "runs" / run_id
        from arena.evidence.checks import record_check
        from arena.evidence.claims import check_sufficiency, check_support

        l3 = check_support(
            {"claim_id": "c-l3", "kind": "fact", "statement": "s", "evidence": ["A1"]},
            anchors={"A1": {"anchor_id": "A1"}},
            evidence_ok=False,  # unresolved, but the cited ref is known
        )
        l4 = check_sufficiency(
            {"claim_id": "c-l4", "kind": "inference", "statement": "s", "evidence": ["A1"]},
            anchors={"A1": {"anchor_id": "A1"}},
        )
        record_check(run_dir, l3)
        record_check(run_dir, l4)
        status, review = self.request("GET", f"/api/v1/runs/{run_id}/review")
        self.assertEqual(status, 200)
        pending = {item["claim_id"]: item for item in review["pending"]}
        self.assertEqual(pending["c-l3"]["refs"], ["A1"])
        self.assertEqual(pending["c-l4"]["refs"], ["A1"])

    def test_review_payload_exposes_the_verified_claim_snapshot(self):
        """V4: the reviewed claim set is the document every consumer reads.

        The Web review payload must project it WITH its content hash so the
        client can prove it saw exactly what was reviewed — and must refuse a
        snapshot whose content no longer matches that hash.
        """
        self._exchange()
        run_id = self._create_run()
        run_dir = self.root / "runs" / run_id
        from arena.review.claims import snapshot_v1
        from arena.review.rubric import build_rubric

        # The candidate must be FROZEN before a snapshot can be built (only
        # eligible, frozen candidates enter a snapshot).
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status_body.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                break
            time.sleep(0.5)

        # A real claim so the content hash has something to bind (an empty
        # claim set hashes identically before and after an edit, which would
        # make the tamper half of this test vacuous).
        worker = run_dir / "workers" / "claude"
        worker.mkdir(parents=True, exist_ok=True)
        (worker / "result.json").write_text(json.dumps({
            "schema_version": "1.0", "summary": "s", "findings": [
                {"finding_id": "F-1", "statement": "重复支付 5000.00 元", "evidence_refs": []},
            ], "assumptions": [], "unresolved_questions": [], "recommendations": [],
        }))
        snapshot = snapshot_v1(run_dir, rubric=build_rubric("Document"))
        self.assertEqual(len(snapshot["claims"]), 1)

        status, review = self.request("GET", f"/api/v1/runs/{run_id}/review")
        self.assertEqual(status, 200)
        projected = review["claim_snapshot"]
        self.assertTrue(projected["verified"])
        self.assertEqual(projected["snapshot_id"], snapshot["snapshot_id"])
        self.assertEqual(projected["snapshot_sha256"], snapshot["snapshot_sha256"])
        self.assertEqual(projected["version"], 1)
        self.assertEqual(projected["claims"][0]["statement"], "重复支付 5000.00 元")

        # A tampered snapshot is refused, never projected as reviewed content.
        path = run_dir / "review" / "claims" / "v1.json"
        body = json.loads(path.read_text())
        body["claims"][0]["statement"] = "被篡改的主张"
        path.write_text(json.dumps(body))
        status, review = self.request("GET", f"/api/v1/runs/{run_id}/review")
        self.assertEqual(status, 200)
        self.assertFalse(review["claim_snapshot"]["verified"])
        self.assertIn("error", review["claim_snapshot"])
        self.assertNotIn("claims", review["claim_snapshot"])

    def test_apply_refuses_document_run(self):
        self._exchange()
        run_id = self._create_run()
        # Document runs: apply is Build-only and refuses honestly (P0-1).
        _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
        version = status_body.get("version")
        status, body = self.request("POST", f"/api/v1/runs/{run_id}/apply", {"expected_version": version, "key": "k", "mode": "plan"})
        self.assertEqual(status, 409)
        self.assertEqual(body["error_code"], "STATE_CONFLICT")



class BuildApplyWebTests(unittest.TestCase):
    """BB03/BB-T11-T13 web contract: Build apply plan->approve->apply->verify is
    real (no NameError), unknown plan_hash refuses, unapproved apply refuses."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        subprocess.run(["git", "-C", str(self.source), "init", "-q"], check=True)
        subprocess.run(["git", "-C", str(self.source), "config", "user.name", "Arena"], check=True)
        subprocess.run(["git", "-C", str(self.source), "config", "user.email", "arena@example.com"], check=True)
        (self.source / "module.py").write_text("VALUE = 1\n")
        subprocess.run(["git", "-C", str(self.source), "add", "module.py"], check=True)
        subprocess.run(["git", "-C", str(self.source), "commit", "-qm", "init"], check=True)
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.cookie = None
        self.csrf = None
        self.last_headers = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        self.last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def _exchange(self):
        status, body = self.request("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def _version(self, run_id):
        return len((self.root / "runs" / run_id / "events.jsonl").read_text().splitlines())

    def _create_build_run(self, key="build-1"):
        self._exchange()
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nTighten module.py.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Build",
                "create_key": key,
            },
        )
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status_body.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                break
            time.sleep(0.5)
        # Test-only terminal+revealed seeding for the apply contract.
        manifest_path = self.root / "runs" / run_id / "manifest.json"
        manifest = json.loads(manifest_path.read_text())
        manifest["run_state"] = "DELIVERED"
        manifest["blind_state"] = "REVEALED"
        manifest_path.write_text(json.dumps(manifest))
        return run_id

    def test_build_apply_plan_approve_apply_verify(self):
        # ADR-R03: Web surface is read-only for real Build plans. Plan without a
        # frozen binding refuses; approve/apply are CLI-only (backend 403);
        # the CLI path keeps full plan/approve/apply/verify.
        from arena.delivery.build_apply import apply_plan, approve_apply, plan_apply

        run_id = self._create_build_run()
        plan = self.request(
            "POST", f"/api/v1/runs/{run_id}/apply",
            {"expected_version": self._version(run_id), "key": "k1", "mode": "plan"},
        )
        self.assertEqual(plan[0], 409, plan[1])
        self.assertEqual(plan[1]["error_code"], "PLAN_NOT_FROZEN")
        for mode in ("approve", "apply"):
            rejected = self.request(
                "POST", f"/api/v1/runs/{run_id}/apply",
                {"expected_version": self._version(run_id), "key": "k2", "mode": mode, "plan_hash": "n" * 32},
            )
            self.assertEqual(rejected[0], 403, rejected[1])
            self.assertEqual(rejected[1]["error_code"], "CLI_ONLY")
        # CLI path: real plan from the operator-specified diff, approve, apply, verify.
        run_dir = self.root / "runs" / run_id
        real_plan = plan_apply(self.source, files=["module.py"], patches={"module.py": "VALUE = 2\n"})
        approval = approve_apply(real_plan, reason="operator")
        applied = apply_plan(self.source, real_plan, approval, run_dir=run_dir)
        self.assertEqual(applied["step"], "apply")
        (run_dir / "apply" / "plan.json").write_text(json.dumps(real_plan))
        approvals_dir = run_dir / "apply" / "approvals"
        approvals_dir.mkdir(parents=True, exist_ok=True)
        (approvals_dir / f"{real_plan['plan_hash']}.json").write_text(json.dumps(approval))
        verified = self.request(
            "POST", f"/api/v1/runs/{run_id}/apply",
            {"expected_version": self._version(run_id), "key": "k4", "mode": "verify", "plan_hash": real_plan["plan_hash"]},
        )
        self.assertEqual(verified[0], 200, verified[1])
        self.assertTrue(verified[1]["verified"])

    def test_web_verify_with_nonempty_persisted_plan(self):
        # Round-3 P1-4: web passes manifest source_root (str) into verify_apply;
        # a non-empty plan used to raise TypeError -> HTTP 500.
        from arena.delivery.build_apply import apply_plan, approve_apply, plan_apply

        run_id = self._create_build_run("build-verify-1")
        run_dir = self.root / "runs" / run_id
        plan = plan_apply(self.source, files=["module.py"], patches={"module.py": "VALUE = 2\n"})
        approval = approve_apply(plan, reason="operator")
        apply_plan(self.source, plan, approval, run_dir=run_dir)
        (run_dir / "apply" / "plan.json").write_text(json.dumps(plan))
        approvals_dir = run_dir / "apply" / "approvals"
        approvals_dir.mkdir(parents=True, exist_ok=True)
        (approvals_dir / f"{plan['plan_hash']}.json").write_text(json.dumps(approval))
        status, verified = self.request(
            "POST", f"/api/v1/runs/{run_id}/apply",
            {"expected_version": self._version(run_id), "key": "k", "mode": "verify", "plan_hash": plan["plan_hash"]},
        )
        self.assertEqual(status, 200, verified)
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["mismatches"], [])

    # ---- Round-5 D1: /deliver delivery_id must be a simple name ----

    def _deliveries_outside_run(self, run_id, needle):
        found = []
        for path in (self.root / "runs").glob(f"*/{needle}*"):
            if path.relative_to(self.root / "runs" / run_id).parts[0] != run_id:
                found.append(str(path))
        return found

    def test_deliver_refuses_traversal_delivery_id(self):
        self._exchange()
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "traversal-1",
            },
        )
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        version = len((self.root / "runs" / run_id / "events.jsonl").read_text().splitlines())
        status, payload = self.request(
            "POST", f"/api/v1/runs/{run_id}/deliver",
            {"mode": "execute", "expected_version": version, "key": "dk", "delivery_id": "../escaped-deliver"},
        )
        self.assertEqual(status, 422, payload)
        self.assertEqual(payload["error_code"], "INVALID_DELIVERY_ID")
        self.assertEqual(self._deliveries_outside_run(run_id, "escaped-deliver"), [])

    def test_deliver_refuses_versions_registry_collision(self):
        # delivery_id ".versions" would mkdir over the versions registry file.
        self._exchange()
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "traversal-2",
            },
        )
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        version = len((self.root / "runs" / run_id / "events.jsonl").read_text().splitlines())
        status, payload = self.request(
            "POST", f"/api/v1/runs/{run_id}/deliver",
            {"mode": "execute", "expected_version": version, "key": "dk", "delivery_id": ".versions"},
        )
        self.assertEqual(status, 422, payload)

    def test_deliver_refuses_absolute_and_nonstring_delivery_id(self):
        self._exchange()
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "traversal-3",
            },
        )
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        version = len((self.root / "runs" / run_id / "events.jsonl").read_text().splitlines())
        for bad in ("/abs-deliver", 12345):
            status, payload = self.request(
                "POST", f"/api/v1/runs/{run_id}/deliver",
                {"mode": "execute", "expected_version": version, "key": "dk", "delivery_id": bad},
            )
            self.assertEqual(status, 422, (bad, payload))

    def test_build_apply_unapproved_is_refused(self):
        # ADR-R03: Web cannot even plan without a frozen binding, and apply is
        # CLI-only — the refusal happens before any unapproved-apply path.
        run_id = self._create_build_run("build-2")
        plan = self.request(
            "POST", f"/api/v1/runs/{run_id}/apply",
            {"expected_version": self._version(run_id), "key": "k1", "mode": "plan"},
        )
        self.assertEqual(plan[0], 409, plan[1])
        status, body = self.request(
            "POST", f"/api/v1/runs/{run_id}/apply",
            {"expected_version": self._version(run_id), "key": "k2", "mode": "apply", "plan_hash": "n" * 32},
        )
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "CLI_ONLY")

    def test_build_apply_unknown_plan_hash_is_refused(self):
        run_id = self._create_build_run("build-3")
        status, body = self.request(
            "POST", f"/api/v1/runs/{run_id}/apply",
            {"expected_version": self._version(run_id), "key": "k1", "mode": "approve", "plan_hash": "n" * 32},
        )
        self.assertEqual(status, 403)
        self.assertEqual(body["error_code"], "CLI_ONLY")


class WebDeepRunTests(unittest.TestCase):
    """BB02 web: review_depth=Deep actually dispatches Deep (no Standard downgrade)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "notes.md").write_text("# Notes\nPayment due within 30 days.\n")
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.cookie = None
        self.csrf = None
        self.last_headers = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        self.last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def test_web_deep_run_accepts_review_strategy_from_config_ref(self):
        # Round-3 P2-4: strategy=review may come from the referenced config
        # rather than the request body; Deep must not be refused then.
        config = default_config()
        config.strategy = "review"
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config-review.json"
        config_path.write_text(json.dumps(config.to_dict()))
        config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self._exchange()
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": config_handle,
                "workspace_type": "Document",
                "review_depth": "Deep",
                "create_key": "deep-web-cfg-1",
            },
        )
        self.assertEqual(status, 201, body)
        manifest = json.loads((self.root / "runs" / body["run_id"] / "manifest.json").read_text())
        self.assertEqual(manifest.get("review_depth"), "Deep")

    def test_web_deep_run_records_deep_events(self):
        self._exchange()
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "review_depth": "Deep",
                "strategy": "review",
                "create_key": "deep-web-1",
            },
        )
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status_body.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                break
            time.sleep(0.5)
        events = [
            json.loads(line)
            for line in (self.root / "runs" / run_id / "events.jsonl").read_text().splitlines()
        ]
        kinds = [event["kind"] for event in events]
        # Phase R R04 fail-closed: no real judge adapter is wired through the
        # Web create path yet, so Deep records INCOMPLETE (never fabricated).
        self.assertIn("DEEP_REVIEW_INCOMPLETE", kinds)
        self.assertNotIn("DEEP_REVIEW_COMPLETED", kinds)
        self.assertEqual(kinds.count("BASELINE_FROZEN"), 1)

    def _exchange(self):
        status, body = self.request("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]


class VerifyThenDeliverWebTests(unittest.TestCase):
    """BB-T10 web: POST /verify resolves anchors, then POST /deliver execute
    creates the delivery version from decided claims."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "notes.md").write_text("# Notes\nPayment due within 30 days.\n")
        config = default_config()
        config.agents = {"claude": AgentConfig(command=str(FAKE_AGENT), enabled=True)}
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.cookie = None
        self.csrf = None
        self.last_headers = {}

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}"}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if self.csrf:
            headers["X-CSRF-Token"] = self.csrf
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        self.last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}

    def _exchange(self):
        status, body = self.request("POST", "/api/v1/session/exchange", {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.cookie = self.last_headers.get("Set-Cookie", "").split(";")[0]
        _, session = self.request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def test_verify_then_deliver_execute(self):
        self._exchange()
        status, body = self.request(
            "POST",
            "/api/v1/runs",
            {
                "task_text": "# Task\nReturn the required JSON.\n",
                "input_handle": self.input_handle,
                "config_ref": self.config_handle,
                "workspace_type": "Document",
                "create_key": "verify-deliver-1",
            },
        )
        self.assertEqual(status, 201, body)
        run_id = body["run_id"]
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            _, status_body = self.request("GET", f"/api/v1/runs/{run_id}")
            if status_body.get("state") in {"AWAITING_JUDGE", "FAILED", "COMPLETED"}:
                break
            time.sleep(0.5)
        run_dir = self.root / "runs" / run_id
        (run_dir / "evidence" / "anchors.json").write_text(json.dumps({
            "A1": {
                "anchor_id": "A1",
                "content_hash": "0" * 64,
                "source_hash": "0" * 64,
                "excerpt_or_value": "Payment due within 30 days.",
                "locator_payload": {"path": "notes.md", "kind": "md"},
            }
        }))
        from arena.delivery.version import RunContext, create_decision

        decision = create_decision(
            RunContext(run_dir),
            claim_id="c1",
            decision_type="accept",
            reason="operator accepted",
            base_version=0,
        )
        # Frozen-verdict artifacts for the anonymous projection (BB-T10 happy path).
        judge = run_dir / "judge"
        judge.mkdir(parents=True, exist_ok=True)
        (judge / "verdict.md").write_text("# Verdict\naccepted\n")
        (judge / "scorecard.json").write_text(json.dumps({"slots": 1, "winner": "A"}))
        version = len((self.root / "runs" / run_id / "events.jsonl").read_text().splitlines())
        status, verified = self.request(
            "POST", f"/api/v1/runs/{run_id}/verify",
            {"anchor_id": "A1", "excerpt": "Payment due within 30 days.", "expected_version": version, "key": "vk"},
        )
        self.assertEqual(status, 200, verified)
        self.assertTrue(verified["results"])
        status, delivered = self.request(
            "POST", f"/api/v1/runs/{run_id}/deliver",
            {"mode": "execute", "expected_version": len((self.root / "runs" / run_id / "events.jsonl").read_text().splitlines()), "key": "dk"},
        )
        self.assertEqual(status, 201, delivered)
        self.assertEqual(delivered["state"], "READY")
        self.assertEqual(delivered["version"], 1)
        self.assertEqual(
            set(delivered["artifact_hashes"]), {"json_file_sha256", "md_file_sha256"}
        )
        artifact = run_dir / "deliveries" / run_id / f"v{delivered['version']}.json"
        record = json.loads((run_dir / "deliveries" / f"{run_id}-v1.json").read_text())
        self.assertEqual(artifact.stat().st_size > 0, True)
        self.assertEqual(
            hashlib.sha256(artifact.read_bytes()).hexdigest(),
            record["artifact_hashes"]["json_file_sha256"],
        )
        self.assertEqual(record["state"], "READY")
