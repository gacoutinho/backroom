#!/usr/bin/env bash
# Backroom installer: venv + deps, bearer token, Accessibility helper, launchd service.
# Safe to re-run. Nothing outside this folder and ~/Library/LaunchAgents is touched.
#
#   ./install.sh [--port 8810] [--host 127.0.0.1] [--label ai.backroom.hub]
#                [--no-service] [--no-helper] [--claude-desktop] [--dry-run]
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"

PORT=8810; HOST=127.0.0.1; LABEL=ai.backroom.hub
SERVICE=1; HELPER=1; CLAUDE_DESKTOP=0; DRY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    --no-service) SERVICE=0; shift ;;
    --no-helper) HELPER=0; shift ;;
    --claude-desktop) CLAUDE_DESKTOP=1; shift ;;
    --dry-run) DRY=1; shift ;;
    -h|--help) sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown option: $1 (try --help)" >&2; exit 64 ;;
  esac
done

say()  { printf '\033[1m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[33m!!\033[0m  %s\n' "$*" >&2; }
run()  { if [ "$DRY" = 1 ]; then printf '   [dry-run] %s\n' "$*"; else "$@"; fi; }
OS="$(uname -s)"
LA_DIR="${BACKROOM_LAUNCH_AGENTS_DIR:-$HOME/Library/LaunchAgents}"
PLIST="$LA_DIR/$LABEL.plist"
HELPER_APP="$ROOT/helper/app/Backroom Helper.app"

# The helper runs as its own app (via `open`), so macOS Accessibility applies to it alone. `open -W` now and
# then returns before the helper ran, so retry until its exit-code file shows up.
helper_call() {
  local out; out="$(mktemp -u /tmp/.backroom-helper.XXXXXX)"
  for _ in 1 2 3 4 5; do
    open -g -n -W -a "$HELPER_APP" --args "$@" --out "$out" >/dev/null 2>&1 || true
    if [ -f "$out.rc" ]; then cat "$out"; rm -f "$out" "$out.rc" "$out.err"; return 0; fi
    sleep 0.3
  done
  rm -f "$out" "$out.err"; echo unknown
}

# ---------------------------------------------------------------- 1. Python venv
say "Python environment (.venv)"
if [ -x .venv/bin/python ] && .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
  echo "   reusing .venv ($(.venv/bin/python --version))"
else
  if command -v uv >/dev/null 2>&1; then
    run uv venv --python 3.13 --seed .venv
  else
    PY=""
    for c in python3.13 python3.12 python3.11 python3.10 python3; do
      if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then PY="$c"; break; fi
    done
    [ -n "$PY" ] || { echo "Python 3.10+ not found. Install it (brew install python@3.13) or uv (brew install uv)." >&2; exit 1; }
    run "$PY" -m venv .venv
  fi
fi
if command -v uv >/dev/null 2>&1; then
  run uv pip install --quiet --python .venv/bin/python -r requirements.txt
else
  run .venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt
fi

# ---------------------------------------------------------------- 2. secrets
say "Bearer token (.secrets/hub_token)"
run mkdir -p .secrets
run chmod 700 .secrets
if [ -s .secrets/hub_token ]; then
  echo "   already exists, keeping it"
elif [ "$DRY" = 1 ]; then
  echo "   [dry-run] would generate a random token"
else
  (umask 077; python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > .secrets/hub_token)
  chmod 600 .secrets/hub_token
  echo "   generated (never printed; read it with: cat .secrets/hub_token)"
fi
if [ ! -e .secrets/.env ]; then
  run cp .env.example .secrets/.env
  run chmod 600 .secrets/.env
fi
if [ "$DRY" != 1 ]; then
  printf 'PORT=%s\nHOST=%s\nLABEL=%s\n' "$PORT" "$HOST" "$LABEL" > .install.conf
fi

# ---------------------------------------------------------------- 3. Accessibility helper (macOS)
if [ "$OS" = Darwin ] && [ "$HELPER" = 1 ]; then
  say "Accessibility helper (drives the Claude and ChatGPT desktop apps)"
  if ! command -v swiftc >/dev/null 2>&1; then
    warn "swiftc not found: run 'xcode-select --install', then re-run ./install.sh. Skipping; the CLI and API bots still work."
  else
    run ./helper/build.sh
    if [ "$DRY" != 1 ]; then
      TRUSTED=$(helper_call check)
      if [ "$TRUSTED" != yes ]; then
        cat <<MSG

   ONE MANUAL STEP (macOS asks you once, nothing can do it for you):
     System Settings > Privacy & Security > Accessibility > turn on "Backroom Helper"
     (the helper only reads the app UI, fills the prompt box and presses Send / New chat)
MSG
        if [ -t 0 ] && [ -t 1 ]; then
          open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility" 2>/dev/null || true
          helper_call trusted >/dev/null
        fi
      else
        echo "   Accessibility already granted"
      fi
    fi
  fi
fi

# ---------------------------------------------------------------- 4. service
if [ "$OS" = Darwin ] && [ "$SERVICE" = 1 ]; then
  say "launchd service ($LABEL, $HOST:$PORT)"
  run mkdir -p "$LA_DIR"
  if [ "$DRY" = 1 ]; then
    echo "   [dry-run] would write $PLIST and (re)load it"
  else
    sed -e "s#@LABEL@#$LABEL#g" -e "s#@PROJECT_DIR@#$ROOT#g" -e "s#@HOME_DIR@#$HOME#g" \
        -e "s#@HOST@#$HOST#g" -e "s#@PORT@#$PORT#g" deploy/backroom.plist.template > "$PLIST"
    plutil -lint "$PLIST" >/dev/null
    DOMAIN="gui/$(id -u)"
    if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
      launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
      for _ in $(seq 1 20); do launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || break; sleep 0.25; done   # bootout is async
    fi
    for try in 1 2 3 4 5; do
      launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null && break
      [ "$try" = 5 ] && { launchctl bootstrap "$DOMAIN" "$PLIST"; exit 1; }
      sleep 1
    done
    launchctl kickstart -k "$DOMAIN/$LABEL" 2>/dev/null || true
    code=000
    for _ in $(seq 1 40); do
      code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/api/bots" || true)
      [ "$code" = 401 ] && break
      sleep 0.5
    done
    if [ "$code" = 401 ]; then echo "   up: http://127.0.0.1:$PORT (401 without the token, as it should be)"
    else warn "service did not answer on port $PORT yet; see $ROOT/hub.log"; fi
  fi
else
  say "Run it by hand"
  echo "   .venv/bin/uvicorn hub:app --host $HOST --port $PORT"
fi

# ---------------------------------------------------------------- 5. optional: Claude Desktop (two-way)
if [ "$CLAUDE_DESKTOP" = 1 ]; then
  say "Claude Desktop config (so Claude can use Backroom too)"
  if [ "$DRY" = 1 ]; then echo "   [dry-run] would merge a 'backroom' entry (with a backup)"; else
    ROOT="$ROOT" python3 - <<'PY'
import json, os, shutil, time
from pathlib import Path
cfg = Path(os.environ.get("BACKROOM_CLAUDE_CONFIG") or Path.home() / "Library/Application Support/Claude/claude_desktop_config.json")
root = Path(os.environ["ROOT"])
data = json.loads(cfg.read_text()) if cfg.exists() else {}
if cfg.exists():
    shutil.copy2(cfg, cfg.with_name(cfg.name + time.strftime(".bak-%Y%m%d-%H%M%S")))
data.setdefault("mcpServers", {})["backroom"] = {"command": str(root / ".venv/bin/python"), "args": [str(root / "bridge_stdio.py")]}
cfg.parent.mkdir(parents=True, exist_ok=True)
cfg.write_text(json.dumps(data, indent=2) + "\n")
print(f"   wrote {cfg} (restart Claude Desktop)")
PY
  fi
fi

# ---------------------------------------------------------------- 6. what to do next
say "Done. Connect your clients:"
BACKROOM_PORT="$PORT" BACKROOM_HOST="$HOST" ./scripts/show-config.sh
