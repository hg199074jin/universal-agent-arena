"""CR-004 regressions: blind identity never reaches a judge prompt, and the
Build baseline keys acceptance results by anonymous slots.

Run: PYTHONPATH=scripts python3 -m unittest tests.unit.review.test_cr004_identity_sanitization -v
"""
import json
import tempfile
import unittest
from pathlib import Path

from arena.review.baseline import (
    _build_acceptance_results,
    baseline_content_hash,
)
from arena.review.evaluators import HttpJudgeEvaluator, sanitize_identity


RUN_ID = "run-blind"
WORKER = "claude-main"
ATTEMPT = f"{RUN_ID}-{WORKER}-1"


class _CapturingAdapter:
    """A protocol double that records the prompt it was handed."""

    supports_tools = False

    def __init__(self):
        self.messages = None

    def judge(self, *, messages, run_dir=None, **kwargs):
        self.messages = messages
        from arena.adapters.base import Envelope

        return Envelope(
            status="SUCCESS",
            final_message=json.dumps({
                "scores": {"evidence": 4.0},
                "evidence_refs": [],
                "rationale": "ok",
            }),
            reason=None,
            usage={"prompt_tokens": 1, "completion_tokens": 1},
            model="synthetic-model",
            provider="synthetic",
        )


class _FakeRun:
    """Minimal run surface: manifest workers + slot map (what production binds)."""

    def __init__(self, worker_ids):
        self.manifest = {"run_id": RUN_ID, "workers": {name: {} for name in worker_ids}}
        self.slot_to_worker = {}


class JudgePromptIdentityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name) / RUN_ID
        self.run_dir.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self, payload, *, run=None):
        adapter = _CapturingAdapter()
        evaluator = HttpJudgeEvaluator(adapter, run=run)
        evaluator(kind="judge", run_dir=self.run_dir, **payload)
        # CR-024: the untrusted payload travels in the user message; identity
        # must be absent from EVERY message, trusted or not.
        for message in adapter.messages:
            self.assertNotIn(WORKER, message["content"])
            self.assertNotIn(ATTEMPT, message["content"])
        return next(m["content"] for m in adapter.messages if m["role"] == "user")

    def test_claim_lineage_source_attempt_id_never_reaches_the_prompt(self):
        claims = [{
            "claim_id": "c1",
            "statement": "cash paid 100.00",
            "source_attempt_id": ATTEMPT,
        }]
        prompt = self._call({"claims": claims})
        self.assertNotIn(WORKER, prompt)
        self.assertNotIn(ATTEMPT, prompt)
        self.assertIn("c1", prompt)
        self.assertIn("cash paid 100.00", prompt)

    def test_worker_id_keys_and_attempt_ids_are_opaque(self):
        payload = {
            "verdicts": [
                {"slot": "A", "worker_id": WORKER, "attempt_id": ATTEMPT, "score": 3.0},
                {"slot": "B", "worker_id": "codex-b", "attempt_id": f"{RUN_ID}-codex-b-1", "score": 2.0},
            ],
        }
        prompt = self._call(payload)
        self.assertNotIn(WORKER, prompt)
        self.assertNotIn("codex-b", prompt)
        self.assertNotIn(ATTEMPT, prompt)
        # Deterministic opaque refs keep per-attempt correlation.
        self.assertIn("attempt_id", prompt)
        self.assertIn("att-", prompt)
        rendered = json.loads(prompt)
        refs = {item["attempt_id"] for item in rendered["input"]["verdicts"]}
        self.assertEqual(len(refs), 2)
        self.assertTrue(all(ref.startswith("att-") for ref in refs))

    def test_sanitized_payload_does_not_mutate_the_caller_payload(self):
        claims = [{"claim_id": "c1", "source_attempt_id": ATTEMPT}]
        payload = {"claims": claims}
        self._call(payload)
        self.assertEqual(claims[0]["source_attempt_id"], ATTEMPT)

    def test_baseline_acceptance_entries_with_worker_keys_are_sanitized(self):
        baseline = {
            "generic_baseline": {
                "build": {
                    "acceptance_results": {
                        WORKER: {"status": "PASSED", "passed": True},
                    },
                },
            },
            "attempt_id": ATTEMPT,
        }
        # Production always binds the run: its worker ids drive the key/value
        # opaque-ref replacement.
        run = _FakeRun([WORKER])
        prompt = self._call({"baseline": baseline}, run=run)
        self.assertNotIn(WORKER, prompt)
        self.assertNotIn(ATTEMPT, prompt)
        self.assertIn("PASSED", prompt)
        self.assertIn("worker-", prompt)

    def test_sanitize_identity_direct(self):
        cleaned = sanitize_identity(
            {
                "worker_id": WORKER,
                "source_attempt_id": ATTEMPT,
                "nested": {"attempt_id": ATTEMPT, "keep": "x"},
                "list": [{"worker_id": "codex-b"}],
            },
            worker_ids=frozenset({WORKER, "codex-b"}),
        )
        rendered = json.dumps(cleaned)
        self.assertNotIn(WORKER, rendered)
        self.assertNotIn("codex-b", rendered)
        self.assertNotIn(ATTEMPT, rendered)
        self.assertEqual(cleaned["nested"]["keep"], "x")


class BaselineAcceptanceSlotTests(unittest.TestCase):
    """CR-004: acceptance results are keyed by public slot and excluded from
    the baseline content identity."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.run_dir = Path(self.tmp.name) / RUN_ID
        self.run_dir.mkdir()
        (self.run_dir / "progress-map.json").write_text(
            json.dumps({"A": WORKER, "B": "codex-b"}), encoding="utf-8",
        )
        self.manifest = {
            "workspace_type": "Build",
            "workers": {
                WORKER: {
                    "postrun_verification": {
                        "status": "PASSED", "passed": True, "returncode": 0,
                        "argv_id": "argv-1", "stdout_hash": "h1", "isolated_post_run": True,
                    },
                },
                "codex-b": {
                    "postrun_verification": {
                        "status": "FAILED", "passed": False, "returncode": 1,
                        "argv_id": "argv-1", "stdout_hash": "h2", "isolated_post_run": True,
                    },
                },
            },
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_acceptance_results_are_keyed_by_public_slot(self):
        results = _build_acceptance_results(self.manifest, self.run_dir)
        self.assertEqual(sorted(results), ["A", "B"])
        self.assertEqual(results["A"]["status"], "PASSED")
        self.assertEqual(results["B"]["status"], "FAILED")
        self.assertNotIn(WORKER, results)
        self.assertNotIn("codex-b", results)

    def test_unknown_worker_gets_a_deterministic_opaque_ref(self):
        manifest = {
            "workers": {
                "ghost-worker": {"postrun_verification": {"status": "PASSED", "passed": True}},
            },
        }
        results = _build_acceptance_results(manifest, self.run_dir)
        keys = list(results)
        self.assertEqual(len(keys), 1)
        self.assertTrue(keys[0].startswith("attempt-"))
        self.assertNotIn("ghost-worker", keys)
        again = _build_acceptance_results(manifest, self.run_dir)
        self.assertEqual(list(again), keys)  # deterministic

    def test_acceptance_results_do_not_move_the_baseline_content_hash(self):
        generic = {
            "build": {
                "source_head": "abc123",
                "acceptance_argv": ["python", "-m", "tests"],
                "acceptance_results": {"A": {"status": "FAILED", "passed": False}},
            },
        }
        content_a = {"generic_baseline": json.loads(json.dumps(generic))}
        content_b = {"generic_baseline": json.loads(json.dumps(generic))}
        content_b["generic_baseline"]["build"]["acceptance_results"] = {
            "A": {"status": "PASSED", "passed": True},
        }
        # Changing post-run candidate acceptance results must not change the
        # baseline's content identity (input-only invariance, F-R02).
        self.assertEqual(baseline_content_hash(content_a), baseline_content_hash(content_b))
        # ...but any OTHER build content still moves the hash (narrow escape).
        content_c = json.loads(json.dumps(content_a))
        content_c["generic_baseline"]["build"]["source_head"] = "different-head"
        self.assertNotEqual(baseline_content_hash(content_a), baseline_content_hash(content_c))
