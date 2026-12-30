"""Phase R follow-up / S10: the budget ledger must be safe ACROSS OS PROCESSES.

RED (baseline b78a032): two independent processes with the same file-backed
ledger both passed the cap check, and one crashed inside os.replace on the
shared `.tmp` name — the last unit of quota could be reserved twice and the
loser failed with an unhandled exception instead of an explicit refusal.

These tests spawn REAL subprocesses (not threads, not two objects in one
process) — the only form that proves the invariant.
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]

WORKER = textwrap.dedent(
    """
    import json, sys, time
    sys.path.insert(0, {root!r})
    from pathlib import Path
    from arena.review.budget import BudgetError, BudgetLedger

    ledger_path, barrier_dir, me = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
    ledger = BudgetLedger(planned_logical_calls=1, hard_cap=1, ledger_path=ledger_path)
    barrier_dir.mkdir(parents=True, exist_ok=True)
    (barrier_dir / me).write_text("ready")
    deadline = time.time() + 30
    while time.time() < deadline and len(list(barrier_dir.glob("p*"))) < 2:
        time.sleep(0.01)
    try:
        ledger.record(logical_stage_calls=1)
        print("RESERVED")
    except BudgetError as exc:
        print("REJECTED " + str(exc))
    print("FILE " + json.dumps(json.loads(ledger_path.read_text()), sort_keys=True))
    """
)


class CrossProcessBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        self.ledger_path = self.root / "budget-ledger.json"
        self.barrier = self.root / "barrier"
        self.script = self.root / "worker.py"
        self.script.write_text(WORKER.format(root=str(ROOT / "scripts")))

    def tearDown(self):
        self.tmp.cleanup()

    def _run_two(self, procs=2):
        env = dict(os.environ)
        env["PYTHONPATH"] = str(ROOT / "scripts")
        handles = [
            subprocess.Popen(
                [sys.executable, str(self.script), str(self.ledger_path), str(self.barrier), f"p{i}"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            for i in range(1, procs + 1)
        ]
        out = []
        for handle in handles:
            stdout, stderr = handle.communicate(timeout=120)
            out.append((handle.returncode, stdout, stderr))
        return out

    def test_two_processes_racing_for_the_last_unit_have_exactly_one_winner(self):
        results = self._run_two()
        for code, stdout, stderr in results:
            self.assertEqual(code, 0, f"a process died instead of refusing cleanly:\n{stderr}")
        verdicts = [line for _, stdout, _ in results for line in stdout.splitlines() if line.startswith(("RESERVED", "REJECTED"))]
        self.assertEqual(len(verdicts), 2, results)
        self.assertEqual(sum(1 for v in verdicts if v == "RESERVED"), 1, verdicts)
        self.assertEqual(sum(1 for v in verdicts if v.startswith("REJECTED")), 1, verdicts)
        ledger = json.loads(self.ledger_path.read_text())
        self.assertEqual(ledger["logical_stage_calls"], 1)
        # Both processes observed the SAME authoritative balance.
        files = [line[5:] for _, stdout, _ in results for line in stdout.splitlines() if line.startswith("FILE ")]
        self.assertEqual(len(set(files)), 1, files)

    def test_five_processes_still_win_exactly_once(self):
        results = self._run_two(procs=5)
        for code, _, stderr in results:
            self.assertEqual(code, 0, stderr)
        verdicts = [line for _, stdout, _ in results for line in stdout.splitlines() if line.startswith(("RESERVED", "REJECTED"))]
        self.assertEqual(sum(1 for v in verdicts if v == "RESERVED"), 1, verdicts)
        self.assertEqual(json.loads(self.ledger_path.read_text())["logical_stage_calls"], 1)

    def test_corrupt_ledger_fails_closed_not_silently_zero(self):
        from arena.review.budget import BudgetError, BudgetLedger

        self.ledger_path.write_text("[]")
        ledger = BudgetLedger(planned_logical_calls=4, hard_cap=4, ledger_path=self.ledger_path)
        with self.assertRaises(BudgetError):
            ledger.record(logical_stage_calls=1)

    def test_bool_in_persisted_metric_is_rejected(self):
        from arena.review.budget import BudgetError, BudgetLedger

        self.ledger_path.write_text(json.dumps({
            "logical_stage_calls": True, "api_requests": 0, "cli_invocations": 0,
            "turns": 0, "tokens": 0, "reached": [], "wall_started_at": 1.0,
        }))
        ledger = BudgetLedger(planned_logical_calls=4, hard_cap=4, ledger_path=self.ledger_path)
        with self.assertRaises(BudgetError):
            ledger.record(logical_stage_calls=1)

    def test_no_temp_files_left_behind(self):
        self._run_two()
        leftovers = [p.name for p in self.root.iterdir() if p.name.endswith(".tmp")]
        self.assertEqual(leftovers, [], f"stray temp files: {leftovers}")


if __name__ == "__main__":
    unittest.main()
