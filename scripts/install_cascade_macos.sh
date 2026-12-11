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

# Warn if running from removable/external volume (e.g. /Volumes/ORICO)
case "$REPO_ROOT" in
  /Volumes/*)
    echo "[cascade-install] WARNING: Repo is on an external volume ($REPO_ROOT). For production stability, deploy runtime code on internal SSD (e.g. \$HOME/Projects/universal-agent-arena-cascade-r3)." >&2
    ;;
esac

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
  chmod 600 "$CFG_FILE"
  echo "[cascade-install] Preserved existing local config: $CFG_FILE"
fi

# 3. Safe symlink helper: NEVER overwrite an unrelated directory or external symlink
safe_link_skill() {
  local target_src="$1"
  local link_path="$2"
  local expected_suffix="docs/round2/zcode-candidate-skill"

  if [ -L "$link_path" ]; then
    local cur_target
    cur_target="$(readlink "$link_path")"
    case "$cur_target" in
      *"$expected_suffix")
        ln -sfn "$target_src" "$link_path"
        ;;
      *)
        echo "[cascade-install] ERROR: Refusing to overwrite unrelated symlink $link_path -> $cur_target" >&2
        exit 3
        ;;
    esac
  elif [ -e "$link_path" ]; then
    echo "[cascade-install] ERROR: Refusing to overwrite existing non-project directory/file at $link_path" >&2
    exit 3
  else
    ln -s "$target_src" "$link_path"
  fi
}

SKILL_SRC="$REPO_ROOT/docs/round2/zcode-candidate-skill"
CAND_DIR="$HOME/.agents/skills-candidates"
mkdir -p "$CAND_DIR"
safe_link_skill "$SKILL_SRC" "$CAND_DIR/adaptive-cascade-runner"
echo "[cascade-install] Staged candidate skill symlink: $CAND_DIR/adaptive-cascade-runner -> $SKILL_SRC"

if [ "$ENABLE_PRODUCTION" = "1" ]; then
  GATE_FILE="$REPO_ROOT/config/release-gate.json"
  python3 - "$REPO_ROOT" "$GATE_FILE" <<'PY'
import json, pathlib, subprocess, sys
repo_root, gate_file = sys.argv[1:3]
gp = pathlib.Path(gate_file)
if not gp.is_file():
    raise SystemExit(f"ERROR: Missing release gate file: {gp}")
gate = json.loads(gp.read_text(encoding="utf-8"))
if gate.get("production_approved") is not True or gate.get("independent_review_verdict") != "GO":
    raise SystemExit(
        f"ERROR: Production activation blocked by release gate (verdict={gate.get('independent_review_verdict')}, production_approved={gate.get('production_approved')})."
    )
head = subprocess.check_output(["git", "-C", repo_root, "rev-parse", "HEAD"], text=True).strip()
if gate.get("approved_commit") != head:
    raise SystemExit(
        f"ERROR: Release gate approved_commit ({gate.get('approved_commit')}) != HEAD ({head})."
    )
dirty = subprocess.check_output(["git", "-C", repo_root, "status", "--porcelain"], text=True).strip()
if dirty:
    raise SystemExit("ERROR: Refusing production activation on a dirty git working tree.")
PY
  mkdir -p "$HOME/.agents/skills" "$HOME/.zcode/skills"
  safe_link_skill "$SKILL_SRC" "$HOME/.agents/skills/adaptive-cascade-runner"
  safe_link_skill "$HOME/.agents/skills/adaptive-cascade-runner" "$HOME/.zcode/skills/adaptive-cascade-runner"
  echo "[cascade-install] Enabled production skill symlinks (verified release-gate.json)."
else
  echo "[cascade-install] Production skill NOT auto-enabled (isolated candidate mode)."
fi

# 4. Run Cascade unit & security tests to verify local health
PYTHONPATH="$REPO_ROOT/scripts" PYTHONUTF8=1 python3 -m unittest \
  "$REPO_ROOT/tests/unit/test_cascade_controller.py" \
  "$REPO_ROOT/tests/unit/test_cascade_cross_platform.py" \
  "$REPO_ROOT/tests/unit/test_cascade_r3_security.py"

echo "[cascade-install] macOS setup complete."
