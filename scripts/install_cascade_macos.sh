#!/usr/bin/env bash
# Idempotent macOS installer for Adaptive Model Cascade (isolated candidate mode by default).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ENABLE_PRODUCTION="${ENABLE_PRODUCTION:-0}"
if [ "${1:-}" = "--enable-production" ]; then
  ENABLE_PRODUCTION=1
fi

echo "[cascade-install] Repo root: $REPO_ROOT"

# 1. Verify existing prerequisites without reinstalling
for cmd in python3 git magpie opencode; do
  if command -v "$cmd" >/dev/null 2>&1; then
    echo "[cascade-install] Found $cmd: $(command -v "$cmd")"
  elif [ "$cmd" = "opencode" ] && [ -x "$HOME/.opencode/bin/opencode" ]; then
    echo "[cascade-install] Found opencode: $HOME/.opencode/bin/opencode"
  else
    echo "[cascade-install] ERROR: Missing required tool '$cmd'" >&2
    exit 1
  fi
done

# 2. Prepare local config directory & config.json (never overwrite existing config!)
CFG_DIR="$HOME/.config/arena-cascade"
HOST_NAME="$(scutil --get LocalHostName 2>/dev/null || hostname -s || echo macos)"
LOG_DIR="$CFG_DIR/logs/$HOST_NAME"
mkdir -p "$CFG_DIR" "$LOG_DIR"
chmod 700 "$CFG_DIR"

CFG_FILE="$CFG_DIR/config.json"
if [ ! -f "$CFG_FILE" ]; then
  python3 - "$REPO_ROOT/config/cascade.example.json" "$CFG_FILE" "$HOST_NAME" "$LOG_DIR" <<'PY'
import json, pathlib, sys
src, dst, host, log_dir = sys.argv[1:5]
data = json.loads(pathlib.Path(src).read_text(encoding="utf-8"))
data.pop("_comment", None)
data["device_id"] = host
data["log_dir"] = log_dir
pathlib.Path(dst).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
PY
  chmod 600 "$CFG_FILE"
  echo "[cascade-install] Created local config: $CFG_FILE"
else
  echo "[cascade-install] Preserved existing local config: $CFG_FILE"
fi

# 3. Install Skill safely: candidate dir by default (until Round 3 passes independent review)
SKILL_SRC="$REPO_ROOT/docs/round2/zcode-candidate-skill"
CAND_DIR="$HOME/.agents/skills-candidates"
mkdir -p "$CAND_DIR"
ln -sfn "$SKILL_SRC" "$CAND_DIR/adaptive-cascade-runner"
echo "[cascade-install] Staged candidate skill symlink: $CAND_DIR/adaptive-cascade-runner -> $SKILL_SRC"

if [ "$ENABLE_PRODUCTION" = "1" ]; then
  mkdir -p "$HOME/.agents/skills" "$HOME/.zcode/skills"
  ln -sfn "$SKILL_SRC" "$HOME/.agents/skills/adaptive-cascade-runner"
  ln -sfn "$HOME/.agents/skills/adaptive-cascade-runner" "$HOME/.zcode/skills/adaptive-cascade-runner"
  echo "[cascade-install] Enabled production skill symlinks (explicit --enable-production)."
else
  echo "[cascade-install] Production skill NOT auto-enabled (isolated R2 compatibility mode)."
fi

# 4. Run Cascade unit tests to verify local health
PYTHONPATH="$REPO_ROOT/scripts" PYTHONUTF8=1 python3 -m unittest \
  "$REPO_ROOT/tests/unit/test_cascade_controller.py" \
  "$REPO_ROOT/tests/unit/test_cascade_cross_platform.py"

echo "[cascade-install] macOS setup complete."
