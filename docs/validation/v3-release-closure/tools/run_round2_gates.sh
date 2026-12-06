#!/usr/bin/env bash
# Round-2 gate evidence runner (set GATE_LOG_PREFIX per frozen SHA).
# Runs the named focused tests for each automated gate, one log per gate.
# G11 is intentionally absent: it requires real models/browser and is recorded
# manually in round2.md. G12 consumes the full-suite logs separately.
set -u

cd "$(dirname "$0")/../../../.." || exit 1
[ -d scripts/arena ] || { echo "not at repository root"; exit 1; }
LOG_DIR="docs/validation/v3-release-closure/logs"
GATE_LOG_PREFIX="${GATE_LOG_PREFIX:-round2}"
PYTHON="${PYTHON:-python3}"
export PYTHONPATH="scripts:."

run_test() {
  local log="$1" dir="$2" pattern="$3"
  {
    printf '### command: PYTHONPATH=scripts:. %s -m unittest discover -s %s -p %s -v\n' "$PYTHON" "$dir" "$pattern"
    "$PYTHON" -m unittest discover -s "$dir" -p "$pattern" -v
    rc=$?
    printf '### exit:%s\n' "$rc"
  } >>"$log" 2>&1
}

run_gate() {
  local gate="$1" log
  log="$LOG_DIR/$GATE_LOG_PREFIX-$gate.log"
  : >"$log"
  shift
  while [ "$#" -gt 0 ]; do
    run_test "$log" "$1" "$2"
    shift 2
  done
  if [ ! -s "$log" ] || ! grep -q '^Ran [1-9]' "$log"; then
    echo "$gate FAIL (no tests executed)"
  elif grep -q '^FAILED\|^ERROR:' "$log" || grep -q '^### exit:[1-9]' "$log"; then
    echo "$gate FAIL"
  else
    echo "$gate PASS"
  fi
}

run_gate g01 \
  tests/unit/runtime test_release_closure_rc01_rc02.py \
  tests/unit/review test_followup_s10_cross_process_budget.py \
  tests/unit/runtime test_followup_s11_external_tickets.py \
  tests/integration test_followup_s11_worker_budget.py

run_gate g02 \
  tests/unit/runtime test_release_closure_rc03.py \
  tests/unit/runtime test_followup_s12_stream_cas.py \
  tests/unit/runtime test_reader_liveness_race.py \
  tests/integration test_doctor_recovery.py

run_gate g03 \
  tests/integration test_release_closure_rc04.py \
  tests/integration test_build_apply.py \
  tests/integration test_build_run.py \
  tests/integration test_build_postrun.py \
  tests/integration test_winner_binding.py

run_gate g04 \
  tests/security test_release_closure_rc05.py \
  tests/security 'test_web_*.py'

run_gate g05 \
  tests/unit/evidence test_release_closure_rc06.py \
  tests/unit/evidence test_formats.py \
  tests/unit/evidence test_docx.py \
  tests/unit/evidence test_ingest.py \
  tests/unit/evidence test_anchors.py \
  tests/e2e test_s26_full_chain.py \
  tests/e2e test_s27_office_bundle.py

run_gate g06 \
  tests/unit/review test_release_closure_rc07.py \
  tests/unit/review test_release_closure_rc14.py \
  tests/unit/review test_release_closure_rc15.py \
  tests/unit/delivery test_synthesis.py \
  tests/e2e test_s27_office_bundle.py

run_gate g07 \
  tests/unit/review test_release_closure_rc08.py \
  tests/unit/review test_followup_v3_baseline_standard.py

run_gate g08 \
  tests/unit/review test_release_closure_rc09.py \
  tests/unit/strategy test_planner.py \
  tests/unit/review test_bb_deep_review.py \
  tests/integration test_six_strategy_e2e.py

run_gate g09 \
  tests/unit/review test_release_closure_rc10.py \
  tests/unit/benchmark test_followup_v6_evaluation_units.py \
  tests/unit/benchmark test_followup_v6_profiles_trends.py \
  tests/integration test_v7_comparison.py

run_gate g10 \
  tests/unit/benchmark test_release_closure_rc11.py \
  tests/unit/benchmark test_backup.py \
  tests/e2e test_install_rollback.py

echo "Done. Logs in $LOG_DIR/round2-g*.log"
