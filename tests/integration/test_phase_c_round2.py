"""Gate C round-2 remediation tests (P1-A..P1-E + P2s).

P1-A frozen plan validation (CLI --plan-hash recompute), CLI integrate.
P1-B R11b narrowed to review/debate (team/hybrid Deep freeze not dead-ended).
P1-C usage emission at finalization, hybrid same-baseline quorum groups.
P1-D pack injection end-to-end (workspace pack/ + oracle exclusion + Web pack_ref).
P1-E Web run creation carries strategy/review_depth/pack_ref.
P2s loader permissions type guard.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from arena.config import AgentConfig, default_config
from arena.runner import start_run, wait_run
from arena.results import determine_quorum
from arena.strategy.taskpacks import PackInjectionError, pack_worker_view
from arena.web import handles
from arena.web.app import create_server

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "scripts" / "arena.py"
FAKE = ROOT / "tests" / "fixtures" / "fake-cli" / "fake_agent.py"
BUILTIN_PACK = ROOT / "packs" / "financial-reconciliation" / "1.0.0"

TASK = "# Task\nReconcile the seeded ledger.\n"


def _config(strategy="race", workers=("claude",)):
    config = default_config()
    config.strategy = strategy
    config.agents = {name: AgentConfig(command=str(FAKE), enabled=True) for name in workers}
    return config


class _Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        (self.source / "ledger.md").write_text("# Ledger\nSeeded anomaly: amount mismatch 165.00.\n")
        self.task = self.root / "TASK.md"
        self.task.write_text(TASK)

    def tearDown(self):
        self.tmp.cleanup()


class PlanHashCliTests(_Case):
    """P1-A: CLI --plan-hash read + canonical recompute validation."""

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), *args, "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )

    def test_mismatched_plan_hash_is_refused(self):
        started = self._cli("start", "--task", str(self.task), "--input", str(self.source),
                            "--strategy", "race", "--plan-hash", "0" * 64)
        self.assertEqual(started.returncode, 2)
        self.assertIn("PLAN_MISMATCH", started.stdout)
        # no run finished for the refused start (no manifest.json under runs/)
        self.assertEqual([], list((self.root / "runs").glob("*/manifest.json")))

    def test_matching_plan_hash_starts_the_run(self):
        from arena.config import resolve_config
        from arena.strategy.planner import build_execution_plan
        from arena.workspaces import content_input_hash

        config_path = self.root / "race-config.json"
        config_path.write_text(json.dumps(default_config().to_dict() | {
            "agents": {"claude": {"command": str(FAKE), "enabled": True},
                       "codex": {"command": str(FAKE), "enabled": True}},
        }))

        resolved = resolve_config(config_path, root=self.root)
        expected = build_execution_plan(
            task_text=TASK,
            input_hash=content_input_hash(self.source, workspace_type="Document"),
            workspace_type="Document",
            race_type=resolved.config.race_type,
            review_depth="Standard",
            strategy="race",
            permissions={},
            limits={},
            risk=None,
            pack_ref=None,
            strategy_budget=getattr(resolved.config, "strategy_budget", {}),
        )
        started = self._cli("start", "--task", str(self.task), "--input", str(self.source),
                            "--config", str(config_path),
                            "--strategy", "race", "--plan-hash", expected["plan_hash"])
        self.assertEqual(started.returncode, 0, started.stderr or started.stdout)
        final = wait_run(self.root, json.loads(started.stdout)["run_id"], timeout=180)
        self.assertEqual(final["state"], "AWAITING_JUDGE")

    def test_plan_hash_bound_to_pack_ref(self):
        # A plan frozen WITH a pack must not be reusable without it.
        from arena.strategy.planner import build_execution_plan
        from arena.workspaces import content_input_hash

        with_pack = build_execution_plan(
            task_text=TASK,
            input_hash=content_input_hash(self.source, workspace_type="Document"),
            workspace_type="Document",
            race_type="Mission",
            review_depth="Standard",
            strategy="race",
            permissions={},
            limits={},
            risk=None,
            pack_ref="financial-reconciliation",
            strategy_budget=default_config().strategy_budget,
        )
        without_pack = build_execution_plan(
            task_text=TASK,
            input_hash=content_input_hash(self.source, workspace_type="Document"),
            workspace_type="Document",
            race_type="Mission",
            review_depth="Standard",
            strategy="race",
            permissions={},
            limits={},
            risk=None,
            pack_ref=None,
            strategy_budget=default_config().strategy_budget,
        )
        self.assertNotEqual(with_pack["plan_hash"], without_pack["plan_hash"])


class TeamIntegrationCliTests(_Case):
    """P1-A/P1-C: team runs stop at AWAITING_INTEGRATION; CLI integrate decides."""

    def test_team_run_waits_for_integration_then_accepts(self):
        run_id = start_run(self.root, self.task, self.source, _config("team", ("claude",)))
        final = wait_run(self.root, run_id, timeout=60)
        self.assertEqual(final["state"], "AWAITING_INTEGRATION")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertIsNone(manifest.get("team_integration_ok"))
        self.assertTrue(manifest.get("awaiting_integration"))

        result = subprocess.run(
            [sys.executable, str(CLI), "integrate", run_id, "--decision", "accept",
             "--reason", "operator integrated the two subtasks", "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        self.assertEqual(json.loads(result.stdout)["integration"], "accept")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertTrue(manifest["team_integration_ok"])
        events = [json.loads(line) for line in (self.root / "runs" / run_id / "events.jsonl").read_text().splitlines() if line.strip()]
        self.assertIn("TEAM_INTEGRATION_PENDING", {e.get("kind") for e in events})
        self.assertIn("TEAM_INTEGRATION_DECIDED", {e.get("kind") for e in events})

    def test_integrate_reject_marks_rejected(self):
        run_id = start_run(self.root, self.task, self.source, _config("team", ("claude",)))
        wait_run(self.root, run_id, timeout=60)
        result = subprocess.run(
            [sys.executable, str(CLI), "integrate", run_id, "--decision", "reject",
             "--reason", "integration failed", "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
        )
        self.assertEqual(result.returncode, 0)
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertFalse(manifest["team_integration_ok"])


class HybridQuorumTests(_Case):
    """P1-C: hybrid ranking only within one (task_ref, baseline_group)."""

    def test_ranking_requires_two_same_group_candidates(self):
        quorum = determine_quorum(
            valid_count=3, requested_count=6, strategy="hybrid",
            candidate_groups=[["w1", "w2"], ["w3"]],
        )
        self.assertTrue(quorum["ranking_allowed"])

    def test_single_candidate_per_group_forbids_ranking(self):
        quorum = determine_quorum(
            valid_count=3, requested_count=3, strategy="hybrid",
            candidate_groups=[["w1"], ["w2"], ["w3"]],
        )
        self.assertFalse(quorum["ranking_allowed"])


class PackInjectionEndToEndTests(_Case):
    """P1-D: --pack freezes + injects worker files; oracle never enters."""

    def test_pack_injected_into_every_workspace(self):
        config = _config("race", ("claude", "codex"))
        config.workspace_root = str((self.root / "workspaces").resolve())
        run_id = start_run(self.root, self.task, self.source, config, pack_ref="financial-reconciliation")
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["pack"]["pack_id"], "financial-reconciliation")
        self.assertEqual(manifest["pack"]["source"], "builtin")
        self.assertTrue(manifest["pack"]["pack_hash"])

        # The pack is injected while the run is live (the runner cleans
        # workspace dirs at the end, so presence is asserted before wait).
        pack_workspaces = [d.parent for d in (self.root / "workspaces").glob("*/pack")] or [
            d.parent for d in (self.root / "workspaces").rglob("pack") if d.is_dir()
        ]
        self.assertEqual(2, len(pack_workspaces))
        for workspace in pack_workspaces:
            injected = sorted(p.relative_to(workspace / "pack").as_posix() for p in (workspace / "pack").rglob("*") if p.is_file())
            self.assertIn("worker-instructions.md", injected)
            self.assertIn("RUBRIC.md", injected)
            self.assertFalse(any("oracle" in part for part in injected))
            self.assertFalse(any("golden-cases" in part for part in injected))
        wait_run(self.root, run_id, timeout=90)

    def test_unknown_pack_ref_refused(self):
        with self.assertRaises(PackInjectionError):
            start_run(self.root, self.task, self.source, _config("race", ("claude",)), pack_ref="no-such-pack")

    def test_runtime_pack_resolves_after_import(self):
        from arena.taskpacks.loader import import_pack

        payload = {
            "pack.yaml": json.dumps({
                "id": "synthetic-pack", "version": "1.0.0", "min_core_version": "1.5.0",
                "workspace_type": "Document", "roles": ["worker"],
                "rubric": "seeded synthetic rubric", "evidence_rules": "numeric anchors",
                "assertions": ["amounts tie"],
            }),
            "task-template.md": "# Synthetic task\n",
            "worker-instructions.md": "Do the synthetic task.\n",
        }
        import_pack(self.root, pack_id="synthetic-pack", version="1.0.0",
                    source_ref="test", authorization_ref="test-auth", pack_bytes=json.dumps(payload).encode())
        run_id = start_run(self.root, self.task, self.source, _config("race", ("claude",)),
                           pack_ref="synthetic-pack")
        self.assertTrue(run_id)
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["pack"]["source"], "runtime")


class WebPackAndPlanTests(_Case):
    """P1-D/P1-E: Web run creation carries pack_ref/strategy; plan preview binds content."""

    def setUp(self):
        super().setUp()
        self.config = default_config()
        self.config.agents = {"claude": AgentConfig(command=str(FAKE), enabled=True)}
        self.config.strategy = "race"
        config_path = self.root / "web-config.json"
        config_path.write_text(json.dumps(self.config.to_dict()))
        self.input_handle = handles.register_handle(self.root, self.source, kind="input")["handle"]
        self.config_handle = handles.register_handle(self.root, config_path, kind="config")["handle"]
        self.server = create_server(self.root)
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_port
        self.cookie = None
        self.csrf = None

    def tearDown(self):
        super().tearDown()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def _request(self, method, path, body=None):
        import http.client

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
        last_headers = dict(response.getheaders())
        connection.close()
        try:
            return response.status, json.loads(raw.decode()) if raw else {}, last_headers
        except json.JSONDecodeError:
            return response.status, {"raw": raw.decode(errors="replace")}, last_headers

    def _login(self):
        status, _, headers = self._request("POST", "/api/v1/session/exchange",
                                           {"code": self.server.app.sessions.issue_code(), "landing_path": "/"})
        self.assertEqual(status, 200)
        self.cookie = headers.get("Set-Cookie", "").split(";")[0]
        _, session, _ = self._request("GET", "/api/v1/session")
        self.csrf = session["csrf_token"]

    def test_run_creation_with_pack_ref_strategy_and_depth(self):
        self._login()
        status, body, _ = self._request("POST", "/api/v1/runs", {
            "task_text": TASK,
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "strategy": "race",
            "review_depth": "Standard",
            "pack_ref": "financial-reconciliation",
            "create_key": "web-pack-test",
        })
        self.assertEqual(status, 201, body)
        manifest = json.loads((self.root / "runs" / body["run_id"] / "manifest.json").read_text())
        self.assertEqual(manifest["strategy"], "race")
        self.assertEqual(manifest["pack"]["pack_id"], "financial-reconciliation")

    def test_unknown_pack_ref_is_404(self):
        self._login()
        status, body, _ = self._request("POST", "/api/v1/runs", {
            "task_text": TASK,
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "pack_ref": "no-such-pack",
            "create_key": "web-pack-404",
        })
        self.assertEqual(status, 404)
        self.assertEqual(body.get("error_code"), "PACK_NOT_FOUND")


class LoaderPermissionGuardTests(unittest.TestCase):
    """P2: permissions must be a JSON object, never a string/list."""

    def test_permissions_string_raises_pack_error(self):
        import arena.taskpacks.loader as loader

        with self.assertRaises(loader.PackError):
            loader.validate_pack(
                {"id": "p", "version": "1.0.0", "min_core_version": "1.5.0",
                 "workspace_type": "Document", "roles": ["worker"], "rubric": "r",
                 "permissions": "network"},
                Path("memory:p"), source="builtin",
            )

    def test_permissions_list_raises_pack_error(self):
        import arena.taskpacks.loader as loader

        with self.assertRaises(loader.PackError):
            loader.validate_pack(
                {"id": "p", "version": "1.0.0", "min_core_version": "1.5.0",
                 "workspace_type": "Document", "roles": ["worker"], "rubric": "r",
                 "permissions": ["network"]},
                Path("memory:p"), source="builtin",
            )


if __name__ == "__main__":
    unittest.main()


class WebPlanHashFlowTests(WebPackAndPlanTests):
    """Round-4 (P0-1/P0-2): /plans via input_handle, /runs plan_hash reuse
    (404 unknown, 409 mismatch, 201 matching) — and CLI/Web hash equality."""

    def _plan_via_web(self, **overrides):
        status, plan, _ = self._request("POST", "/api/v1/plans", {
            "task_text": TASK,
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "strategy": "race",
            "review_depth": "Standard",
            **overrides,
        })
        self.assertEqual(status, 201, plan)
        return plan

    def test_plans_via_input_handle_matches_cli_hash(self):
        self._login()
        web_plan = self._plan_via_web()
        import subprocess
        import sys

        cli = subprocess.run(
            [sys.executable, str(CLI), "plan", "--task", str(self.task), "--input", str(self.source),
             "--strategy", "race", "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            env={"PYTHONPATH": "scripts"},
        )
        self.assertEqual(cli.returncode, 0, cli.stderr or cli.stdout)
        cli_plan = json.loads(cli.stdout)
        self.assertEqual(cli_plan["plan_hash"], web_plan["plan_hash"])
        self.assertEqual(cli_plan["policy_hash"], web_plan["policy_hash"])

    def test_runs_reuse_matching_plan_hash(self):
        self._login()
        plan = self._plan_via_web()
        status, body, _ = self._request("POST", "/api/v1/runs", {
            "task_text": TASK,
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "strategy": "race",
            "review_depth": "Standard",
            "pack_ref": None,
            "plan_hash": plan["plan_hash"],
            "create_key": "web-plan-reuse",
        })
        self.assertEqual(status, 201, body)
        manifest = json.loads((self.root / "runs" / body["run_id"] / "manifest.json").read_text())
        self.assertEqual(manifest["execution_plan"]["plan_hash"], plan["plan_hash"])

    def test_runs_reject_unknown_plan_hash(self):
        self._login()
        status, body, _ = self._request("POST", "/api/v1/runs", {
            "task_text": TASK,
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "strategy": "race",
            "review_depth": "Standard",
            "plan_hash": "0" * 64,
            "create_key": "web-plan-404",
        })
        self.assertEqual(status, 404)
        self.assertEqual(body.get("error_code"), "PLAN_NOT_FOUND")

    def test_runs_reject_mismatched_plan_hash(self):
        self._login()
        plan = self._plan_via_web()
        status, body, _ = self._request("POST", "/api/v1/runs", {
            "task_text": "# Different task\n",
            "input_handle": self.input_handle,
            "config_ref": self.config_handle,
            "workspace_type": "Document",
            "strategy": "race",
            "review_depth": "Standard",
            "plan_hash": plan["plan_hash"],
            "create_key": "web-plan-409",
        })
        self.assertEqual(status, 409)
        self.assertEqual(body.get("error_code"), "PLAN_MISMATCH")


class ResolvePackTraversalTests(_Case):
    """Round-4 (P1-3): pack_ref path segments must be simple names."""

    def test_traversal_pack_id_refused(self):
        from arena.strategy.taskpacks import resolve_pack

        with self.assertRaises(PackInjectionError):
            resolve_pack(self.root, "../etc")

    def test_traversal_pack_version_refused(self):
        from arena.strategy.taskpacks import resolve_pack

        with self.assertRaises(PackInjectionError):
            resolve_pack(self.root, "financial-reconciliation@../etc")

    def test_valid_pack_still_resolves(self):
        from arena.strategy.taskpacks import resolve_pack

        pack_dir, doc = resolve_pack(self.root, "financial-reconciliation")
        self.assertEqual(pack_dir.name, "1.0.0")


class IntegrateGuardTests(_Case):
    """Round-4 (P1-2): integrate refuses already-decided / non-pending runs."""

    def _cli(self, *args):
        return subprocess.run(
            [sys.executable, str(CLI), *args, "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
        )

    def test_double_integrate_refused(self):
        run_id = start_run(self.root, self.task, self.source, _config("team", ("claude",)))
        wait_run(self.root, run_id, timeout=60)
        first = self._cli("integrate", run_id, "--decision", "accept", "--reason", "ok")
        self.assertEqual(first.returncode, 0, first.stderr or first.stdout)
        second = self._cli("integrate", run_id, "--decision", "reject", "--reason", "again")
        self.assertEqual(second.returncode, 2)
        self.assertIn("already decided", second.stdout)

    def test_integrate_non_team_refused(self):
        run_id = start_run(self.root, self.task, self.source, _config("race", ("claude",)))
        # Let the run settle before the temp dir is torn down (no race
        # between the runner subprocess and TemporaryDirectory.cleanup).
        try:
            wait_run(self.root, run_id, timeout=120)
        except Exception:
            pass
        result = self._cli("integrate", run_id, "--decision", "accept", "--reason", "x")
        self.assertEqual(result.returncode, 2)


class DeepReviewEntryTests(_Case):
    """Round-5 (P1): CLI/Web review_depth='Deep' must land on the frozen plan."""

    def _config_file(self, strategy="debate"):
        config = default_config()
        config.strategy = strategy
        if strategy == "debate":
            # A debate config must declare Deep in-file (validate() enforces
            # it); --review-depth is an additional CLI override.
            config.review_depth = "Deep"
        config.agents = {"claude": AgentConfig(command=str(FAKE), enabled=True),
                         "codex": AgentConfig(command=str(FAKE), enabled=True)}
        path = self.root / f"{strategy}-config.json"
        path.write_text(json.dumps(config.to_dict()))
        return path

    def test_cli_deep_debate_starts_and_freezes_deep(self):
        import subprocess

        result = subprocess.run(
            [sys.executable, str(CLI), "start", "--task", str(self.task), "--input", str(self.source),
             "--config", str(self._config_file()), "--strategy", "debate",
             "--review-depth", "Deep", "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
            env={**os.environ, "PYTHONPATH": "scripts"},
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        run_id = json.loads(result.stdout)["run_id"]
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["execution_plan"]["review_depth"], "Deep")
        final = wait_run(self.root, run_id, timeout=180)
        self.assertEqual(final["state"], "AWAITING_JUDGE")

    def test_cli_deep_debate_overrides_standard_race_config(self):
        # Discriminating variant WITHOUT touching real CLIs: the config file
        # declares race/Standard with fake agents (neither debate nor Deep
        # in-file), so the Deep plan_hash can only come from the CLI overrides
        # (R4 tree: execution_plan is None here -> the test fails there).
        import subprocess

        config = default_config()  # race / Standard in-file
        config.agents = {"claude": AgentConfig(command=str(FAKE), enabled=True),
                         "codex": AgentConfig(command=str(FAKE), enabled=True)}
        config_path = self.root / "standard-race-config.json"
        config_path.write_text(json.dumps(config.to_dict()))
        result = subprocess.run(
            [sys.executable, str(CLI), "start", "--task", str(self.task), "--input", str(self.source),
             "--config", str(config_path), "--strategy", "debate", "--review-depth", "Deep",
             "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
            env={**{k: v for k, v in os.environ.items() if k != "ARENA_CONFIG"}, "PYTHONPATH": "scripts"},
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        run_id = json.loads(result.stdout)["run_id"]
        manifest = json.loads((self.root / "runs" / run_id / "manifest.json").read_text())
        self.assertEqual(manifest["execution_plan"]["review_depth"], "Deep")
        final = wait_run(self.root, run_id, timeout=180)
        self.assertEqual(final["state"], "AWAITING_JUDGE")

    def test_cli_hybrid_deep_is_refused_not_silently_downgraded(self):
        # RC09: team/hybrid + Deep has no executable review plan. The CLI must
        # refuse it with an actionable error (and the planner must refuse to
        # freeze a plan for it), not silently run Standard.
        from arena.config import ConfigError
        from arena.strategy.planner import PlanError, build_execution_plan
        from arena.workspaces import content_input_hash

        with self.assertRaises(PlanError):
            build_execution_plan(
                task_text=TASK,
                input_hash=content_input_hash(self.source, workspace_type="Document"),
                workspace_type="Document",
                race_type=default_config().race_type,
                review_depth="Deep",
                strategy="hybrid",
                permissions={},
                limits={},
                risk=None,
                pack_ref=None,
                strategy_budget=default_config().strategy_budget,
            )
        config_path = self._config_file("hybrid")
        result = subprocess.run(
            [sys.executable, str(CLI), "start", "--task", str(self.task), "--input", str(self.source),
             "--config", str(config_path), "--strategy", "hybrid",
             "--review-depth", "Deep",
             "--root", str(self.root)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
            env={**{k: v for k, v in os.environ.items() if k != "ARENA_CONFIG"}, "PYTHONPATH": "scripts"},
        )
        self.assertEqual(result.returncode, 2, result.stderr or result.stdout)
        self.assertIn("CONFIG_INVALID", result.stdout)
        self.assertIn("no executable review plan", result.stdout)
        self.assertFalse((self.root / "runs").exists())

    def test_over_cap_usage_keeps_event_and_record(self):
        from arena.review.budget import BudgetError
        from arena.runner import _record_run_usage
        from arena.strategy.budget import strategy_ledger

        run_dir = self.root / "runs" / "synthetic-run"
        run_dir.mkdir(parents=True)
        config = default_config()
        config.strategy_budget = {"race": {"logical_calls": 1, "hard_cap": 1}}
        manifest = {
            "run_id": "synthetic-run", "strategy": "race",
            "workers": {"w1": {}, "w2": {}},
            "config": {"max_concurrency": 2,
                       "strategy_budget": {"race": {"logical_calls": 1, "hard_cap": 1}}},
        }
        (run_dir / "manifest.json").write_text(json.dumps(manifest))

        class _Run:
            pass

        synthetic = _Run()
        synthetic.run_dir = run_dir
        synthetic.manifest = manifest

        # record() raises BudgetError past the cap; the helper must still emit.
        ledger = strategy_ledger("race", config)
        with self.assertRaises(BudgetError):
            ledger.record(logical_stage_calls=2)
        self.assertTrue(ledger.budget_reached("logical_stage_calls"))

        _record_run_usage(synthetic, self.root, "race")
        events = [json.loads(l) for l in (run_dir / "events.jsonl").read_text().splitlines() if l.strip()]
        self.assertIn("STRATEGY_BUDGET_REACHED", {e.get("kind") for e in events})
        usage_records = [json.loads(l) for l in (run_dir / "usage.jsonl").read_text().splitlines() if l.strip()]
        self.assertEqual(len(usage_records), 1)
        # N5 (round-3 review): the run-scoped shared ledger MUST exist after
        # _record_run_usage — deleting ledger_path in production would pass
        # this test without it (I1 had no regression teeth).
        self.assertTrue(
            (run_dir / "budget-ledger.json").is_file(),
            "_record_run_usage did not write the run-scoped budget ledger",
        )
        ledger_payload = json.loads((run_dir / "budget-ledger.json").read_text())
        # The rejected charge never mutates the count; the OBSERVED fact that
        # the cap was reached must survive (N5: the book exists after over-cap).
        self.assertEqual(ledger_payload["logical_stage_calls"], 0)
        self.assertIn("logical_stage_calls", ledger_payload["reached"])
